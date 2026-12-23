import io
import json
from datetime import timedelta

from openpyxl import load_workbook

from app.store import utcnow
from app.worker import call_cost_paise, parse_execution
from tests.conftest import signup, top_up

SETUP = {"business_name": "Acme Solar", "product_details": "Rooftop solar, 3kW from 1.5L",
         "sales_instructions": "Book a free site visit.", "language": "Tamil",
         "welcome_message": "Vanakkam {customer_name}", "voice": "kavya"}
CSV = b"name,phone,City,Last Purchase\nAsha,9876543210,Chennai,Inverter\nRavi,9876543211,Madurai,\nMeena,9876543212,Salem,Panels\n"


def ready_campaign(client, csv=CSV):
    cid = client.post("/api/campaigns").json()["campaign_id"]
    assert client.put(f"/api/campaigns/{cid}/setup", json=SETUP).status_code == 200
    assert client.post(f"/api/campaigns/{cid}/leads", files={"file": ("leads.csv", csv, "text/csv")}).status_code == 200
    return cid


def test_sign_in_and_logout(client):
    assert client.get("/api/me").status_code == 401
    me = signup(client)
    assert me["email"] == "owner@example.com" and me["name"] == "Owner" and me["balance_paise"] == 0
    assert client.post("/api/auth/session", json={"access_token": "forged-token-123"}).status_code == 401
    res = client.post("/api/auth/session", json={"access_token": "unverified:new@example.com"})
    assert res.status_code == 401 and "confirm your email" in res.json()["detail"]
    client.post("/api/auth/logout")
    assert client.get("/api/me").status_code == 401
    assert signup(client)["id"] == me["id"]  # same account -> same wallet


def test_topup_credited_once(client, payments):
    signup(client)
    assert client.post("/api/wallet/topups", json={"amount_rupees": 50}).status_code == 422  # below ₹100 minimum
    res = client.post("/api/wallet/topups", json={"amount_rupees": 500})
    assert res.status_code == 201 and res.json()["checkout_url"].startswith("https://rzp.io/")
    assert payments.links[0]["amount"] == 50000 and "/dashboard?topup=" in payments.links[0]["callback"]
    assert client.post("/api/wallet/topups/verify").json()["balance_paise"] == 0  # not paid yet
    payments.pay_all()
    assert client.post("/api/wallet/topups/verify").json()["balance_paise"] == 50000
    assert client.post("/api/wallet/topups/verify").json()["balance_paise"] == 50000  # never twice
    history = client.get("/api/wallet").json()["history"]
    assert history[0]["type"] == "topup" and history[0]["amount_paise"] == 50000


def test_full_workflow_with_billing(client, bolna, payments):
    signup(client)
    cid = ready_campaign(client)
    res = client.post(f"/api/campaigns/{cid}/start")
    assert res.status_code == 402 and "₹20" in res.json()["detail"]  # below the low-balance limit
    top_up(client, payments, 500)

    res = client.post(f"/api/campaigns/{cid}/start")
    assert res.status_code == 200 and res.json()["campaign"]["status"] == "running"
    assert "bolna_agent_id" not in res.json()["campaign"] and "user_id" not in res.json()["campaign"]
    agent = bolna.agents[0]
    assert agent["language"] == "Tamil" and agent["_voice"]["id"] == "kavya"  # the agent the customer chose
    assert [v["name"] for v in client.get("/api/voices").json()] == ["Arjun", "Kavya"]

    client.worker.tick()
    assert len(bolna.calls) == 2  # concurrency limit
    agent_id, phone, data = bolna.calls[0]
    assert data == {"customer_name": "Asha", "customer_details": "City: Chennai; Last Purchase: Inverter",
                    "city": "Chennai", "last_purchase": "Inverter"}

    bolna.executions["exec-0"] = {
        "id": "exec-0", "status": "completed", "transcript": "assistant: hi\nuser: yes please",
        "summary": "Asha booked a site visit.",
        "extracted_data": {"General": {"Outcome": {"value": "Interested"}, "Callback time": {"value": "Saturday 10 am"},
                                       "Key points": {"value": "Asked about subsidy"}}},
        "conversation_duration": 90, "telephony_data": {"recording_url": "https://rec/0"},
    }
    bolna.executions["exec-1"] = {"id": "exec-1", "status": "no-answer"}
    client.worker.tick()
    # webhook for the same call must not bill twice
    client.post("/api/webhooks/bolna", json={"id": "exec-0"})
    bolna.executions["exec-2"] = {"id": "exec-2", "status": "completed", "transcript": "assistant: hello",
                                  "conversation_duration": 7}
    client.worker.tick()

    data = client.get(f"/api/campaigns/{cid}").json()
    assert data["campaign"]["status"] == "completed"
    assert data["stats"]["answered_calls"] == 2 and data["stats"]["seconds"] == 97
    assert data["stats"]["cost_paise"] == 1500 + 117  # 90 s = ₹15.00, 7 s = ₹1.17 (rounded up)
    assert data["balance_paise"] == 50000 - 1617
    by_name = {l["name"]: l for l in data["leads"]}
    assert by_name["Ravi"]["cost_paise"] == 0  # unanswered calls are free
    assert by_name["Asha"]["outcome"] == "interested" and by_name["Asha"]["callback_time"] == "Saturday 10 am"
    assert by_name["Meena"]["outcome"] == "no_answer"  # picked up but never spoke
    assert data["stats"]["booked"] == 1
    assert bolna.deleted == []  # the agent stays at Bolna (dashboard reports) until the results are deleted

    history = client.get("/api/wallet").json()["history"]
    assert any(h["type"] == "campaign" and h["amount_paise"] == -1617 and h["calls"] == 2 for h in history)

    res = client.get(f"/api/campaigns/{cid}/export")
    assert res.status_code == 200 and "Acme-Solar" in res.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(res.content))
    assert wb.sheetnames == ["Summary", "Results", "Transcripts"]
    summary = {r[0]: r[1] for r in wb["Summary"].iter_rows(values_only=True) if r[0]}
    assert summary["Business name"] == "Acme Solar" and summary["AI voice"] == "Kavya"
    assert summary["Call language"] == "Tamil" and summary["Total leads"] == 3
    assert summary["Total cost (₹)"] == 16.17
    rows = list(wb["Results"].iter_rows(values_only=True))
    assert rows[0] == ("#", "Name", "Phone", "City", "Last Purchase", "Call status", "Outcome", "Call booked for",
                       "Summary", "Key points", "Talk time", "Cost (₹)", "Called at (IST)")
    assert rows[1][1:8] == ("Asha", "+919876543210", "Chennai", "Inverter", "Answered", "Interested", "Saturday 10 am")
    assert rows[1][9] == "Asked about subsidy" and rows[1][10] == "1:30" and rows[1][11] == 15.0
    assert summary["Calls booked (time agreed)"] == 1


def test_low_balance_pauses_and_resumes(client, bolna, payments, settings):
    signup(client)
    top_up(client, payments, 100)
    cid = ready_campaign(client)
    client.post(f"/api/campaigns/{cid}/start")
    client.worker.tick()
    # a long call drains the wallet below the ₹20 low-balance limit
    bolna.executions["exec-0"] = {"id": "exec-0", "status": "completed", "conversation_duration": 492}
    bolna.executions["exec-1"] = {"id": "exec-1", "status": "busy"}
    client.worker.tick()
    data = client.get(f"/api/campaigns/{cid}").json()
    assert data["balance_paise"] == 10000 - 8200  # ₹18 left, below ₹20
    assert data["campaign"]["low_balance"] is True and len(bolna.calls) == 2  # Meena not called yet
    top_up(client, payments, 200)
    client.worker.tick()
    assert len(bolna.calls) == 3
    assert client.get(f"/api/campaigns/{cid}").json()["campaign"]["low_balance"] is False


def test_campaigns_are_private_and_autofilled(client, payments):
    signup(client)
    cid = ready_campaign(client)
    second = client.post("/api/campaigns").json()["campaign_id"]
    prefilled = client.get(f"/api/campaigns/{second}").json()["campaign"]
    assert prefilled["business_name"] == "Acme Solar" and prefilled["language"] == "Tamil"
    assert prefilled["voice"] == "kavya" and prefilled["prefilled"] is True
    assert [c["id"] for c in client.get("/api/campaigns").json()] == [second, cid]

    client.post("/api/auth/logout")
    signup(client, email="other@example.com")
    assert client.get(f"/api/campaigns/{cid}").status_code == 404
    assert client.get(f"/api/campaigns/{cid}/export").status_code == 404
    assert client.get("/api/campaigns").json() == []


def test_stop_skips_pending(client, bolna, payments):
    signup(client)
    top_up(client, payments)
    cid = ready_campaign(client)
    client.post(f"/api/campaigns/{cid}/start")
    client.worker.tick()
    assert client.post(f"/api/campaigns/{cid}/stop").json()["campaign"]["status"] == "stopped"
    for eid in ("exec-0", "exec-1"):
        bolna.executions[eid] = {"id": eid, "status": "busy"}
    client.worker.tick()
    leads = client.get(f"/api/campaigns/{cid}").json()["leads"]
    assert [l["status"] for l in leads] == ["busy", "busy", "skipped"]
    assert bolna.deleted == []


def test_unknown_language_rejected(client):
    signup(client)
    cid = client.post("/api/campaigns").json()["campaign_id"]
    assert client.put(f"/api/campaigns/{cid}/setup", json={**SETUP, "language": "Klingon"}).status_code == 422
    assert client.put(f"/api/campaigns/{cid}/setup", json={**SETUP, "language": "Malayalam"}).status_code == 422
    assert client.get("/api/config").json()["languages"] == ["English", "Hindi", "Tamil", "Telugu", "Kannada"]


def test_campaign_set_up_in_a_retired_language_asks_for_a_new_one(client, bolna, payments):
    signup(client)
    top_up(client, payments, 500)
    cid = ready_campaign(client)
    client.store.update_campaign(cid, language="Malayalam")  # saved before Malayalam was retired
    res = client.post(f"/api/campaigns/{cid}/start")
    assert res.status_code == 422 and "no longer offered" in res.json()["detail"]
    assert not bolna.agents


def test_call_timeout(client, bolna, payments):
    signup(client)
    top_up(client, payments)
    cid = ready_campaign(client, b"name,phone\nA,9876543210\n")
    client.post(f"/api/campaigns/{cid}/start")
    client.worker.tick()
    client.worker.tick(utcnow() + timedelta(hours=2))
    data = client.get(f"/api/campaigns/{cid}").json()
    assert data["leads"][0]["status"] == "timed_out"
    assert data["campaign"]["status"] == "completed"


def test_lead_data_deleted_seven_days_after_finish(client, bolna, payments):
    signup(client)
    top_up(client, payments)
    draft = client.post("/api/campaigns").json()["campaign_id"]           # never started
    done = ready_campaign(client, b"name,phone\nA,9876543210\n")
    client.post(f"/api/campaigns/{done}/start")
    client.worker.tick()
    bolna.executions["exec-0"] = {"id": "exec-0", "status": "completed", "transcript": "user: hi",
                                  "conversation_duration": 30}
    client.worker.tick()
    assert client.get(f"/api/campaigns/{done}").json()["campaign"]["status"] == "completed"

    client.worker._last_purge = None
    client.worker.tick(utcnow() + timedelta(days=6))
    assert client.get(f"/api/campaigns/{done}").status_code == 200       # still downloadable on day 6
    assert client.get(f"/api/campaigns/{done}/export").status_code == 200
    assert bolna.deleted == []                                           # Bolna agent kept for its dashboard
    client.worker._last_purge = None
    client.worker.tick(utcnow() + timedelta(days=8))
    assert client.get(f"/api/campaigns/{done}").status_code == 404       # leads and results gone
    assert bolna.deleted == ["agent-1"]                                  # and the Bolna agent with them
    assert client.get(f"/api/campaigns/{draft}").status_code == 404
    assert client.store.get_leads(done) == []
    history = client.get("/api/wallet").json()["history"]                  # cost totals are kept
    assert any(h["type"] == "campaign" and h["amount_paise"] == -500 for h in history)
    assert client.get("/api/me").status_code == 200


def test_running_campaign_survives_a_restart(settings, bolna, payments):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from tests.conftest import FakeAuth

    first = create_app(settings, bolna=bolna, payments=payments, auth=FakeAuth(), run_worker=False)
    with TestClient(first) as c:
        signup(c)
        top_up(c, payments)
        cid = ready_campaign(c)
        c.post(f"/api/campaigns/{cid}/start")
        first.state.worker.tick()                     # two calls in progress, one lead waiting
        cookies = dict(c.cookies)
    assert len(bolna.calls) == 2

    # "crash": a brand-new app on the same database carries on with the campaign
    second = create_app(settings, bolna=bolna, payments=payments, auth=FakeAuth(), run_worker=False)
    with TestClient(second, cookies=cookies) as c:
        for eid in ("exec-0", "exec-1"):
            bolna.executions[eid] = {"id": eid, "status": "completed", "transcript": "user: yes",
                                     "conversation_duration": 60, "extracted_data": {"outcome": "interested"}}
        second.state.worker.tick()
        assert len(bolna.calls) == 3                  # the waiting lead is called after the restart
        bolna.executions["exec-2"] = {"id": "exec-2", "status": "no-answer"}
        second.state.worker.tick()
        data = c.get(f"/api/campaigns/{cid}").json()
        assert data["campaign"]["status"] == "completed"
        assert [l["outcome"] for l in data["leads"]] == ["interested", "interested", "no_answer"]
        assert data["balance_paise"] == 50000 - 2000  # both answered calls billed exactly once


def test_wallet_transaction_log(client, bolna, payments):
    signup(client)
    top_up(client, payments, 200)
    cid = ready_campaign(client, b"name,phone\nA,9876543210\n")
    client.post(f"/api/campaigns/{cid}/start")
    client.worker.tick()
    bolna.executions["exec-0"] = {"id": "exec-0", "status": "completed", "transcript": "user: hi",
                                  "conversation_duration": 90}
    client.worker.tick()
    user = client.get("/api/me").json()
    log = client.accounts.transactions(user["id"])
    assert [(t["kind"], t["amount_paise"], t["balance_after_paise"]) for t in log] == [
        ("call", -1500, 18500), ("topup", 20000, 20000)]

def test_call_cost():
    assert call_cost_paise(0, 1000) == 0
    assert call_cost_paise(60, 1000) == 1000
    assert call_cost_paise(1, 1000) == 17


def test_parse_execution_variants():
    f = parse_execution({"status": "completed", "transcript": [{"role": "user", "content": "hi"}],
                         "extracted_data": json.dumps({"outcome": {"value": "callback requested"}})})
    assert f["outcome"] == "interested" and f["transcript"] == "user: hi" and f["summary"] == "user: hi"
    assert parse_execution({"status": "scheduled"})["status"] == "in-progress"
    assert "outcome" not in parse_execution({"status": "ringing"})
    assert "outcome" not in parse_execution({"status": "call-disconnected"})


def test_parse_execution_nested_extraction():
    f = parse_execution({
        "status": "completed", "conversation_duration": 16, "transcript": "assistant: hi\nuser: hello",
        "extracted_data": {"General": {"Call Summary": {"subjective": "Customer wants a demo."},
                                       "Outcome": {"value": "Interested"}}},
        "telephony_data": {"duration": 16, "recording_url": "https://api.bolna.ai/recordings/call/x"},
    })
    assert f["summary"] == "Customer wants a demo." and f["outcome"] == "interested"
    assert f["duration_seconds"] == 16 and f["recording_url"].endswith("/x")


def test_answered_calls_are_interested_or_not():
    talk = "assistant: hello\nuser: tell me"
    base = {"status": "completed", "transcript": talk}
    assert parse_execution({**base, "extracted_data": {"outcome": "not interested"}})["outcome"] == "not_interested"
    assert parse_execution({**base, "extracted_data": {"outcome": "wrong number"}})["outcome"] == "wrong_number"
    # a booked time means interested even without an outcome
    f = parse_execution({**base, "extracted_data": {"callback_time": "tomorrow 5 pm"}})
    assert f["outcome"] == "interested" and f["callback_time"] == "tomorrow 5 pm"
    assert parse_execution({**base, "extracted_data": {"callback_time": "none"}})["callback_time"] is None
    # no extraction from Bolna: judged from the summary, never "completed"
    assert parse_execution({**base, "summary": "Customer is not interested at the moment."})["outcome"] == "not_interested"
    # Words like "visit" in the summary are no longer taken as interest (the agent mentions them too).
    assert parse_execution({**base, "summary": "Agent offered a site visit; customer gave no clear answer."}
                           )["outcome"] == "no_response"
    assert parse_execution({**base, "summary": "Short chat."})["outcome"] == "no_response"
    # Answering machines and "not reachable" announcements are voicemail, never interested.
    assert parse_execution({**base, "answered_by_voice_mail": True})["outcome"] == "voicemail"
    machine = "assistant: hello\nuser: The number you have dialled is switched off, please try again later"
    assert parse_execution({"status": "completed", "transcript": machine,
                            "summary": "Outcome: interested"})["outcome"] == "voicemail"
    tamil = "assistant: வணக்கம்\nuser: நீங்கள் அழைக்கும் எண் தொடர்பு கொள்ள முடியாது"
    assert parse_execution({"status": "completed", "transcript": tamil})["outcome"] == "voicemail"
    assert parse_execution({"status": "completed", "transcript": "assistant: hello"})["outcome"] == "no_answer"


def test_campaign_starts_only_once(client, bolna, payments):
    from app.bolna import BolnaError
    signup(client)
    top_up(client, payments)
    cid = ready_campaign(client)
    store = client.app.state.store
    seen = []
    real_create = bolna.create_agent

    def create_agent(campaign, webhook_url, voice=None):
        # A second click arriving while the agent is being created must not start the campaign again.
        seen.append((store.get_campaign(cid)["status"], store.transition_campaign(cid, "setup", "starting")))
        if len(seen) == 1:
            raise BolnaError("Bolna is down")
        return real_create(campaign, webhook_url, voice)

    bolna.create_agent = create_agent
    assert client.post(f"/api/campaigns/{cid}/start").status_code == 502
    assert store.get_campaign(cid)["status"] == "setup"  # failed start can be retried
    assert client.post(f"/api/campaigns/{cid}/start").json()["campaign"]["status"] == "running"
    assert seen == [("starting", False), ("starting", False)]
    assert client.post(f"/api/campaigns/{cid}/start").status_code == 409
    assert len(bolna.agents) == 1


def test_stop_during_last_call_stays_stopped(client, bolna, payments):
    signup(client)
    top_up(client, payments)
    cid = ready_campaign(client, b"name,phone\nA,9876543210\nB,9876543211\n")
    client.post(f"/api/campaigns/{cid}/start")
    store = client.app.state.store
    campaign = store.get_campaign(cid)  # the worker's copy, read while still running
    leads = store.leads_with_status(cid, ("pending",))
    client.post(f"/api/campaigns/{cid}/stop")
    for lead in leads:  # leads picked before the stop are not called
        client.worker.dial(campaign, lead, utcnow())
    assert bolna.calls == []
    client.worker.process_campaign(campaign, utcnow())
    assert client.get(f"/api/campaigns/{cid}").json()["campaign"]["status"] == "stopped"
    assert store.get_campaign(cid)["finished_at"]


def test_call_placed_but_not_saved_is_recovered_by_webhook(client, bolna, payments):
    signup(client)
    top_up(client, payments)
    cid = ready_campaign(client, b"name,phone\nA,9876543210\n")
    client.post(f"/api/campaigns/{cid}/start")
    store = client.app.state.store
    lead = store.get_leads(cid)[0]
    # The server stopped right after Bolna accepted the call: lead is "dialing" with no execution id.
    store.claim_dial(lead["id"])
    store.update_lead(lead["id"], called_at=utcnow().isoformat())
    bolna.executions["exec-x"] = {"id": "exec-x", "status": "completed", "agent_id": "agent-1",
                                  "user_number": "+919876543210", "transcript": "user: yes, interested",
                                  "conversation_duration": 60}
    assert client.post("/api/webhooks/bolna", json={"id": "exec-x"}).status_code == 200
    data = client.get(f"/api/campaigns/{cid}").json()
    assert data["leads"][0]["status"] == "completed" and data["leads"][0]["cost_paise"] == 1000
    assert data["balance_paise"] == 50000 - 1000
    # A call from some other agent or number is ignored.
    bolna.executions["exec-y"] = {"id": "exec-y", "status": "completed", "agent_id": "other",
                                  "user_number": "+919876543210"}
    assert client.post("/api/webhooks/bolna", json={"id": "exec-y"}).status_code == 200
    assert client.get("/api/me").json()["balance_paise"] == 49000


def test_sign_in_edge_cases(client):
    accounts = client.accounts
    a = accounts.user_for_identity("auth-a", "a@example.com", "A")
    b = accounts.user_for_identity("auth-b", "b@example.com", "B")
    # B changes their Supabase email to one A already uses: sign-in still works, B keeps their address.
    assert accounts.user_for_identity("auth-b", "a@example.com", "B")["email"] == "b@example.com"
    # B changes to a free address: followed.
    assert accounts.user_for_identity("auth-b", "new@example.com", "B")["email"] == "new@example.com"
    # Same person signing in again (e.g. a second tab) gets the same account.
    assert accounts.user_for_identity("auth-a", "a@example.com", "A")["id"] == a["id"]
    assert b["id"] != a["id"]


def test_campaign_list_counts(client, bolna, payments):
    signup(client)
    top_up(client, payments)
    draft = client.post("/api/campaigns").json()["campaign_id"]
    cid = ready_campaign(client)
    client.post(f"/api/campaigns/{cid}/start")
    client.worker.tick()  # 2 calls ringing, 1 waiting

    def counts():
        return {c["id"]: (c["leads"], c["done"], c["business_name"]) for c in client.get("/api/campaigns").json()}

    assert counts() == {cid: (3, 0, "Acme Solar"), draft: (0, 0, None)}  # draft made before any setup
    client.post(f"/api/campaigns/{cid}/stop")
    assert counts()[cid] == (3, 1, "Acme Solar")  # the waiting lead is skipped
    bolna.executions["exec-0"] = {"id": "exec-0", "status": "busy"}
    client.worker.tick()
    assert counts()[cid] == (3, 2, "Acme Solar")  # one call finished, one still ringing


def test_finished_call_logged_once_without_personal_data(client, bolna, payments, caplog):
    import logging
    signup(client)
    top_up(client, payments)
    cid = ready_campaign(client, b"name,phone\nAsha,9876543210\n")
    client.post(f"/api/campaigns/{cid}/start")
    client.worker.tick()
    bolna.executions["exec-0"] = {"id": "exec-0", "status": "completed", "conversation_duration": 30,
                                  "transcript": "assistant: Vanakkam Asha\nassistant: Kekkudha?\n",
                                  "telephony_data": {"hangup_reason": "silence timeout"}}
    with caplog.at_level(logging.INFO, logger="app.worker"):
        client.worker.tick()
        client.post("/api/webhooks/bolna", json={"id": "exec-0"})  # same call reported again
    lines = [r.getMessage() for r in caplog.records if "call finished" in r.getMessage()]
    assert len(lines) == 1
    assert "agent_turns=2 customer_turns=0" in lines[0] and "hangup=silence timeout" in lines[0]
    assert "Asha" not in lines[0] and "9876543210" not in lines[0]


def test_language_switching_can_be_turned_off(settings):
    import dataclasses
    import httpx
    from app.bolna import BolnaClient, load_voices
    sent = []

    def handler(request):
        if request.url.path != "/v2/agent":  # extraction setup after the agent is created
            return httpx.Response(201, json={"id": "x"})
        transcriber = json.loads(request.content)["agent_config"]["tasks"][0]["tools_config"]["transcriber"]
        sent.append(transcriber["language"] == "unknown")  # Sarvam auto-detects the customer's language
        return httpx.Response(200, json={"agent_id": "a"})

    for switching, expected in ((True, [True]), (False, [False])):
        sent.clear()
        client = BolnaClient(dataclasses.replace(settings, bolna_api_key="k", language_switching=switching))
        client._http = httpx.Client(base_url="https://api.bolna.ai", transport=httpx.MockTransport(handler))
        client.create_agent({"id": "abcdefgh1", "business_name": "A", "product_details": "p",
                             "sales_instructions": "s", "language": "Tamil"}, None, load_voices(settings.voices_path)[1])
        assert sent == expected


def test_extraction_that_arrives_after_the_call_fills_the_columns(client, bolna, payments, caplog):
    import logging
    signup(client)
    top_up(client, payments)
    cid = ready_campaign(client, b"name,phone\nAsha,9876543210\n")
    client.post(f"/api/campaigns/{cid}/start")
    client.worker.tick()
    call = {"id": "exec-0", "status": "completed", "conversation_duration": 30,
            "transcript": "assistant: Vanakkam\nuser: Saturday vaanga"}
    bolna.executions["exec-0"] = dict(call)
    client.worker.tick()  # call over, no extraction yet
    assert client.get(f"/api/campaigns/{cid}").json()["campaign"]["status"] == "completed"
    # Bolna's follow-up task finishes a little later; no webhook needed, the worker keeps checking.
    bolna.executions["exec-0"] = {**call, "extracted_data": {"outcome": "interested", "callback_time": "Saturday 10 am",
                                                             "key_points": "Asked about EMI"}}
    with caplog.at_level(logging.INFO, logger="app.worker"):
        assert client.worker.tick() is False  # nothing left to wait for
    lead = client.get(f"/api/campaigns/{cid}").json()["leads"][0]
    assert lead["callback_time"] == "Saturday 10 am" and lead["outcome"] == "interested"
    assert any("extraction received" in r.getMessage() for r in caplog.records)
    assert client.get("/api/me").json()["balance_paise"] == 50000 - 500  # billed once


def test_gives_up_waiting_for_extraction_and_logs_what_bolna_sent(client, bolna, payments, caplog):
    import logging
    signup(client)
    top_up(client, payments)
    cid = ready_campaign(client, b"name,phone\nAsha,9876543210\n")
    client.post(f"/api/campaigns/{cid}/start")
    client.worker.tick()
    bolna.executions["exec-0"] = {"id": "exec-0", "status": "completed", "transcript": "user: hi", "summary": "s"}
    client.worker.tick()
    with caplog.at_level(logging.WARNING, logger="app.worker"):
        assert client.worker.tick(utcnow() + timedelta(minutes=11)) is False
    warning = next(r.getMessage() for r in caplog.records if "no extraction" in r.getMessage())
    assert "execution_fields=id,status,summary,transcript" in warning


class FakeExtractor:
    """Stands in for Claude reading a call."""

    def __init__(self, result):
        self.result, self.calls = result, []

    def extract(self, transcript, business_name=None):
        self.calls.append((transcript, business_name))
        return self.result


def test_claude_fills_the_result_columns_once_per_answered_call(settings, bolna, payments):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from tests.conftest import FakeAuth
    extractor = FakeExtractor({"callback_time": "Saturday 10 am", "key_points": "Asked about EMI"})
    app = create_app(settings, bolna=bolna, payments=payments, auth=FakeAuth(), run_worker=False,
                     extractor=extractor)
    with TestClient(app) as client:
        client.worker = app.state.worker
        signup(client)
        top_up(client, payments)
        cid = ready_campaign(client, b"name,phone\nAsha,9876543210\nRavi,9876543211\n")
        client.post(f"/api/campaigns/{cid}/start")
        client.worker.tick()
        bolna.executions["exec-0"] = {"id": "exec-0", "status": "completed", "conversation_duration": 60,
                                      "transcript": "assistant: Vanakkam\nuser: Saturday 10 vaanga",
                                      "summary": "Customer declined."}  # Outcome is still decided from this
        bolna.executions["exec-1"] = {"id": "exec-1", "status": "completed", "conversation_duration": 5,
                                      "transcript": "assistant: Hello?"}  # nobody spoke
        client.worker.tick()
        client.post("/api/webhooks/bolna", json={"id": "exec-0"})  # same call reported again
        client.worker.tick()
        leads = client.get(f"/api/campaigns/{cid}").json()["leads"]
    lead = leads[0]
    # A booked time always means Interested, even though the summary sounded negative (checked after a re-report too).
    assert (lead["callback_time"], lead["outcome"]) == ("Saturday 10 am", "interested")
    assert leads[1]["outcome"] == "no_answer" and leads[1]["callback_time"] is None
    assert extractor.calls == [("assistant: Vanakkam\nuser: Saturday 10 vaanga", "Acme Solar")]  # once, answered only


def test_without_claude_the_columns_fall_back_to_bolna(client, bolna, payments):
    assert client.worker.extractor is None  # no ANTHROPIC_API_KEY in tests


class FakeNamer:
    """Stands in for Claude's name conversion: Tamil script for the names it knows."""

    def __init__(self, fail=False):
        self.fail, self.asked = fail, []

    def spoken_names(self, names, language):
        self.asked.append((language, list(names)))
        if self.fail:
            raise RuntimeError("Claude unavailable")
        known = {"Asha": "ஆஷா", "Ravi": "ரவி", "Acme Solar": "ஆக்மி சோலார்"}
        return {n: known[n] for n in names if n in known}


def _start_with_namer(settings, bolna, payments, namer, language="Tamil"):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from tests.conftest import FakeAuth
    app = create_app(settings, bolna=bolna, payments=payments, auth=FakeAuth(), run_worker=False, extractor=namer)
    with TestClient(app) as c:
        signup(c)
        top_up(c, payments)
        cid = c.post("/api/campaigns").json()["campaign_id"]
        c.put(f"/api/campaigns/{cid}/setup", json={**SETUP, "language": language, "welcome_message": ""})
        c.post(f"/api/campaigns/{cid}/leads", files={"file": ("l.csv", CSV, "text/csv")})
        assert c.post(f"/api/campaigns/{cid}/start").status_code == 200
        app.state.worker.tick()
        export = c.get(f"/api/campaigns/{cid}").json()["leads"]
    return export


def test_names_are_written_for_the_voice_in_the_call_language(settings, bolna, payments):
    namer = FakeNamer()
    leads = _start_with_namer(settings, bolna, payments, namer)
    language, names = namer.asked[0]
    assert language == "Tamil" and names[0] == "Acme Solar" and "Asha" in names   # one batch, once per campaign
    sent = {user_data["customer_name"] for _, _, user_data in bolna.calls}
    assert {"ஆஷா", "ரவி"} <= sent                                    # the voice gets the Tamil spelling
    assert bolna.agents[0]["spoken_names"]["Acme Solar"] == "ஆக்மி சோலார்"  # given to the agent builder
    assert {l["name"] for l in leads} >= {"Asha", "Ravi"}              # results and exports keep the original


def test_name_help_never_blocks_a_campaign(settings, bolna, payments):
    namer = FakeNamer(fail=True)
    _start_with_namer(settings, bolna, payments, namer)
    assert {user_data["customer_name"] for _, _, user_data in bolna.calls} >= {"Asha", "Ravi"}


def test_english_calls_skip_conversion_but_fix_capitals(settings, bolna, payments):
    from app.bolna import readable
    namer = FakeNamer()
    _start_with_namer(settings, bolna, payments, namer, language="English")
    assert namer.asked == []
    assert readable("INTUVORA") == "Intuvora" and readable("LG") == "LG" and readable("Sabari") == "Sabari"



def test_greeting_and_prompt_use_the_spoken_business_name():
    from app.bolna import build_system_prompt, build_welcome_message, call_user_data
    campaign = {"business_name": "INTUVORA", "product_details": "p", "sales_instructions": "s", "language": "Tamil",
                "spoken_names": {"INTUVORA": "இன்டுவோரா", "Sabari": "சபரி"}}
    assert "இன்டுவோரா" in build_welcome_message(campaign) and "INTUVORA" not in build_welcome_message(campaign)
    prompt = build_system_prompt(campaign, "Kavya", True)
    assert 'Say INTUVORA as "இன்டுவோரா"' in prompt and "Never spell a name letter by" in prompt
    plain = build_system_prompt({**campaign, "business_name": "Sri Solar", "spoken_names": {}}, "Kavya", True)
    assert "Say Sri Solar as" not in plain  # no "say X as X" when the name needs no help
    assert call_user_data(campaign, {"name": "Sabari"})["customer_name"] == "சபரி"
    assert call_user_data({**campaign, "spoken_names": {}}, {"name": "SABARI"})["customer_name"] == "Sabari"


def test_claude_marks_answering_machines_as_voicemail_not_interested(settings, bolna, payments):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from tests.conftest import FakeAuth
    extractor = FakeExtractor({"outcome": "voicemail", "callback_time": None, "key_points": None})
    app = create_app(settings, bolna=bolna, payments=payments, auth=FakeAuth(), run_worker=False,
                     extractor=extractor)
    with TestClient(app) as client:
        signup(client)
        top_up(client, payments)
        cid = ready_campaign(client, b"name,phone\nAsha,9876543210\n")
        client.post(f"/api/campaigns/{cid}/start")
        app.state.worker.tick()
        # Bolna's own summary wrongly says interested and invents a time; Claude heard a caller tune / machine.
        bolna.executions["exec-0"] = {"id": "exec-0", "status": "completed", "conversation_duration": 25,
                                      "transcript": "assistant: Hello\nuser: Please leave your message",
                                      "summary": "Agent pitched.\nOutcome: interested\nBooked for: tomorrow"}
        app.state.worker.tick()
        client.post("/api/webhooks/bolna", json={"id": "exec-0"})  # reported again later
        app.state.worker.tick()
        lead = client.get(f"/api/campaigns/{cid}").json()["leads"][0]
    assert lead["outcome"] == "voicemail" and not lead["callback_time"]


def test_bolna_low_balance_pauses_calls_without_losing_leads(client, bolna, payments, caplog):
    import logging
    from app.worker import PROVIDER_RETRY
    signup(client)
    top_up(client, payments)
    cid = ready_campaign(client)                                         # three leads
    bolna.balance_low = True
    client.post(f"/api/campaigns/{cid}/start")
    now = utcnow()
    with caplog.at_level(logging.ERROR):
        client.worker.tick(now)
    data = client.get(f"/api/campaigns/{cid}").json()
    assert [l["status"] for l in data["leads"]] == ["pending"] * 3       # waiting, not failed
    assert data["campaign"]["provider_paused"] is True and data["campaign"]["status"] == "running"
    assert "BOLNA BALANCE LOW" in caplog.text
    assert data["balance_paise"] == 50000                                # nothing charged

    bolna.balance_low = False                                            # Bolna topped up
    client.worker.tick(now + timedelta(minutes=1))                       # still within the pause
    assert bolna.calls == []
    client.worker.tick(now + PROVIDER_RETRY + timedelta(seconds=1))      # retried automatically
    data = client.get(f"/api/campaigns/{cid}").json()
    assert len(bolna.calls) == 2 and data["campaign"]["provider_paused"] is False


def test_balance_low_reported_after_dialling_puts_the_lead_back(client, bolna, payments):
    signup(client)
    top_up(client, payments)
    cid = ready_campaign(client, b"name,phone\nAsha,9876543210\n")
    client.post(f"/api/campaigns/{cid}/start")
    client.worker.tick()
    bolna.executions["exec-0"] = {"id": "exec-0", "status": "balance-low"}
    client.worker.tick()
    data = client.get(f"/api/campaigns/{cid}").json()
    assert data["leads"][0]["status"] == "pending" and not data["leads"][0].get("outcome")
    assert data["campaign"]["provider_paused"] is True and data["campaign"]["status"] == "running"


def test_call_latency_is_logged_as_numbers_only(caplog):
    import logging
    from app.worker import log_call_result
    execution = {"id": "e9", "latency_data": {"turns": [{"transcriber": 0.42, "llm": 1.8, "synthesizer": 2.9,
                                                         "text": "customer words never logged"}],
                                              "first_audio_ms": 5100}}
    with caplog.at_level(logging.INFO):
        log_call_result({"execution_id": "e9"}, execution, {"status": "completed", "transcript": ""})
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("call latency"))
    assert "turns.0.llm=1.8" in line and "turns.0.synthesizer=2.9" in line and "first_audio_ms=5100" in line
    assert "customer words" not in line


def test_default_price_is_rs_6_per_minute_billed_per_second(monkeypatch):
    from app.config import load_settings
    monkeypatch.delenv("PRICE_PER_MINUTE_PAISE", raising=False)
    assert load_settings().price_per_minute_paise == 600  # Rs 6 per minute
    assert call_cost_paise(0, 600) == 0  # unanswered: free
    assert call_cost_paise(1, 600) == 10  # 1 second: 10 paise
    assert call_cost_paise(30, 600) == 300  # half a minute: Rs 3
    assert call_cost_paise(60, 600) == 600  # one minute: Rs 6
    assert call_cost_paise(90, 600) == 900  # 1.5 minutes: Rs 9
    assert call_cost_paise(600, 600) == 6000  # ten minutes: Rs 60


MIXED = b"name,phone\nAsha,9876543210\nJohn,+12025550123\nRavi,9876543211\n"


def _mixed_app(settings, bolna, payments, **overrides):
    import dataclasses
    from fastapi.testclient import TestClient
    from app.main import create_app
    from tests.conftest import FakeAuth
    app = create_app(dataclasses.replace(settings, max_concurrent_calls=5, **overrides), bolna=bolna,
                     payments=payments, auth=FakeAuth(), run_worker=False)
    return app, TestClient(app)


def test_leads_outside_india_go_through_the_international_agent(settings, bolna, payments):
    app, c = _mixed_app(settings, bolna, payments, international_telephony="twilio",
                        international_from_number="", bolna_from_number="+918000000000")
    with c:
        signup(c)
        top_up(c, payments)
        cid = ready_campaign(c, MIXED)
        res = c.post(f"/api/campaigns/{cid}/start")
        assert res.status_code == 200 and "bolna_intl_agent_id" not in res.json()["campaign"]
        assert [a["_telephony"] for a in bolna.agents] == [None, "twilio"]  # Plivo agent as before, plus Twilio
        app.state.worker.tick()
        routes = {phone: (agent, frm) for agent, phone, _ in bolna.calls for frm in [None]}
        assert routes["+919876543210"][0] == "agent-1" and routes["+919876543211"][0] == "agent-1"
        assert routes["+12025550123"][0] == "agent-twilio"


def test_india_only_campaign_is_unchanged_with_international_routing_on(settings, bolna, payments):
    app, c = _mixed_app(settings, bolna, payments, international_telephony="twilio")
    with c:
        signup(c)
        top_up(c, payments)
        cid = ready_campaign(c)  # all +91
        assert c.post(f"/api/campaigns/{cid}/start").status_code == 200
        assert [a["_telephony"] for a in bolna.agents] == [None]  # no second agent
        app.state.worker.tick()
        assert {agent for agent, _, _ in bolna.calls} == {"agent-1"}


def test_international_routing_is_off_by_default(settings, bolna, payments):
    app, c = _mixed_app(settings, bolna, payments)
    with c:
        signup(c)
        top_up(c, payments)
        cid = ready_campaign(c, MIXED)
        assert c.post(f"/api/campaigns/{cid}/start").status_code == 200
        assert [a["_telephony"] for a in bolna.agents] == [None]
        app.state.worker.tick()
        assert {agent for agent, _, _ in bolna.calls} == {"agent-1"}  # every lead on today's agent


def test_failed_international_agent_cancels_the_start(settings, bolna, payments):
    from app.bolna import BolnaError
    app, c = _mixed_app(settings, bolna, payments, international_telephony="twilio")
    real = bolna.create_agent

    def create_agent(campaign, webhook_url, voice=None, telephony=None):
        if telephony:
            raise BolnaError('Bolna POST /v2/agent returned 400: {"message": "twilio not connected"}')
        return real(campaign, webhook_url, voice)

    bolna.create_agent = create_agent
    with c:
        signup(c)
        top_up(c, payments)
        cid = ready_campaign(c, MIXED)
        res = c.post(f"/api/campaigns/{cid}/start")
        assert res.status_code == 502 and "twilio" in res.json()["detail"]
        assert bolna.deleted == ["agent-1"]  # no half-started campaign
        assert c.get(f"/api/campaigns/{cid}").json()["campaign"]["status"] == "setup"
