"""Fills a call's Outcome, Call booked for and Key points by having Claude read the transcript.

Used when ANTHROPIC_API_KEY is set. It does not depend on Bolna returning extracted data: after an answered call,
the transcript Bolna already gives us is sent to Claude, which returns the two fields as JSON.
"""

import json
import logging

import anthropic

from .config import Settings

log = logging.getLogger(__name__)

MODEL = "claude-haiku-5-5"  # fast and inexpensive; enough for two fields per call

SYSTEM = (
    "You read transcripts of outbound sales phone calls made by an AI agent for an Indian business. The customer "
    "may speak any Indian language, English, or a mix. Fill the fields from what was actually said; never guess.\n"
    "- outcome: interested = the customer clearly showed interest, asked about the offer, or agreed to a call "
    "back, visit, demo or meeting; not_interested = they declined or weren't keen; no_response = a real person "
    "answered but didn't engage or gave no clear answer; voicemail = no real person (answering machine, voicemail "
    "greeting, 'number not reachable / switched off' announcement, caller tune, IVR); wrong_number = they said it's "
    "the wrong number or don't know the business. If unsure whether they're interested, don't choose interested.\n"
    "- callback_time: the date and time the customer agreed to for a call back, visit, demo or meeting, written "
    "in English as they said it (for example \"Saturday 10 am\", \"tomorrow evening\"). Empty string if no time "
    "was agreed.\n"
    "- key_points: one short sentence in English with the customer's main questions, objections or commitments. "
    "Empty string if they said nothing of substance."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "outcome": {"type": "string",
                    "enum": ["interested", "not_interested", "no_response", "voicemail", "wrong_number"]},
        "callback_time": {"type": "string"},
        "key_points": {"type": "string"},
    },
    "required": ["outcome", "callback_time", "key_points"],
    "additionalProperties": False,
}


class CallExtractor:
    def __init__(self, api_key: str):
        self._client = anthropic.Anthropic(api_key=api_key)

    def extract(self, transcript: str, business_name: str | None = None) -> dict | None:
        """{"callback_time", "key_points"} for a call, or None if Claude couldn't be used."""
        context = f"Business: {business_name}\n\n" if business_name else ""
        try:
            response = self._client.messages.create(
                model=MODEL,
                max_tokens=4000,
                system=SYSTEM,
                messages=[{"role": "user",
                           "content": f"{context}<transcript>\n{transcript}\n</transcript>"}],
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            )
        except anthropic.AuthenticationError:
            log.error("ANTHROPIC_API_KEY was rejected; call results can't be filled in")
            return None
        except anthropic.APIStatusError as exc:
            log.warning("Claude could not read the call (HTTP %s): %s", exc.status_code, exc.message)
            return None
        except anthropic.APIConnectionError as exc:
            log.warning("could not reach Claude: %s", exc)
            return None
        if response.stop_reason in ("refusal", "max_tokens"):
            log.warning("Claude did not return call results (stop_reason=%s)", response.stop_reason)
            return None
        text = next((block.text for block in response.content if block.type == "text"), "")
        try:
            data = json.loads(text)
        except ValueError:
            log.warning("Claude returned call results that aren't JSON")
            return None
        result = {key: (data.get(key) or "").strip() or None for key in ("callback_time", "key_points")}
        outcome = (data.get("outcome") or "").strip()
        result["outcome"] = outcome if outcome in OUTCOMES else None
        if result["outcome"] in ("voicemail", "wrong_number"):  # no real conversation: nothing was booked
            result["callback_time"] = None
        return result


    def pronunciations(self, text: str, language: str) -> list[dict]:
        """[{"word", "say_as"}] for the brand names and English words a {language} voice would say wrongly."""
        try:
            response = self._client.messages.create(
                model=MODEL,
                max_tokens=8000,
                system=PRONUNCIATION_SYSTEM.format(language=language),
                messages=[{"role": "user", "content": f"<business_text>\n{text}\n</business_text>"}],
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": PRONUNCIATION_SCHEMA}},
            )
        except anthropic.APIError as exc:
            log.warning("Claude could not prepare pronunciations: %s", exc)
            return []
        if response.stop_reason in ("refusal", "max_tokens"):
            return []
        text_out = next((block.text for block in response.content if block.type == "text"), "")
        try:
            rules = json.loads(text_out).get("rules") or []
        except ValueError:
            return []
        return [{"word": r["word"].strip()[:50], "say_as": r["say_as"].strip()[:100]} for r in rules
                if (r.get("word") or "").strip() and (r.get("say_as") or "").strip()
                and r["word"].strip().lower() != r["say_as"].strip().lower()]

    def spoken_names(self, names: list[str], language: str) -> dict[str, str]:
        """{name: how it is written to be said in `language`} for people's, place and brand names, so the voice
        pronounces them properly (Sabari -> சபரி in Tamil, not "saabaarii"; Intuvora as a word, not spelled out).
        Names Claude can't convert are left out; the caller keeps the original for those."""
        result: dict[str, str] = {}
        unique = list(dict.fromkeys(n.strip() for n in names if n and n.strip()))
        for start in range(0, len(unique), NAME_BATCH):
            batch = unique[start:start + NAME_BATCH]
            try:
                response = self._client.messages.create(
                    model=MODEL,
                    max_tokens=16000,
                    system=SPOKEN_NAMES_SYSTEM.format(language=language),
                    messages=[{"role": "user", "content": json.dumps(batch, ensure_ascii=False)}],
                    output_config={"effort": "low", "format": {"type": "json_schema", "schema": SPOKEN_SCHEMA}},
                )
            except anthropic.APIError as exc:
                log.warning("Claude could not convert names for speech: %s", exc)
                break
            if response.stop_reason in ("refusal", "max_tokens"):
                log.warning("Claude did not convert names for speech (stop_reason=%s)", response.stop_reason)
                break
            text = next((block.text for block in response.content if block.type == "text"), "")
            try:
                items = json.loads(text).get("names") or []
            except ValueError:
                log.warning("Claude returned name conversions that aren't JSON")
                break
            for item in items:
                original, spoken = (item.get("original") or "").strip(), (item.get("spoken") or "").strip()
                if original in batch and spoken:
                    result[original] = spoken
        return result


PRONUNCIATION_SYSTEM = (
    "You prepare a pronunciation list for a text-to-speech voice speaking {language} on an Indian sales phone call. "
    "From the business text, list the words the voice is likely to say wrongly: brand, company and product names "
    "(especially ones in capitals or unusual spellings, like ZIFM), acronyms, and the English technical or business "
    "words a salesperson for this business will say (for example software, app, dashboard, subscription). Also add "
    "up to ten such English words likely in this conversation even if not in the text.\n"
    "For each, give `word` exactly as it would be written and `say_as`: how to write it so a {language} voice says "
    "it the way people in India say it. For Indian languages write say_as in {language}'s own script as it sounds "
    "(for Tamil: software -> சாஃப்ட்வேர்); for English write a plain respelling only if needed (ZIFM -> Zif em). "
    "Keep a real spelled-out acronym spelled out (HDFC -> H D F C). At most 40 entries; skip ordinary words the "
    "voice says correctly."
)
PRONUNCIATION_SCHEMA = {
    "type": "object",
    "properties": {"rules": {"type": "array", "items": {
        "type": "object",
        "properties": {"word": {"type": "string"}, "say_as": {"type": "string"}},
        "required": ["word", "say_as"], "additionalProperties": False}}},
    "required": ["rules"],
    "additionalProperties": False,
}
OUTCOMES = ("interested", "not_interested", "no_response", "voicemail", "wrong_number")
NAME_BATCH = 200
SPOKEN_NAMES_SYSTEM = (
    "You prepare names for a text-to-speech voice speaking {language} on a phone call. For each name in the JSON "
    "list, write it the way it should be written so a {language} voice pronounces it correctly, keeping its "
    "pronunciation (never translate its meaning):\n"
    "- Indian people's names and place names: in {language}'s own script, as a native speaker says them "
    "(for Tamil: Sabari -> சபரி, Karthik -> கார்த்திக்).\n"
    "- Brand, company and product names: in {language}'s own script as they are pronounced, as one word "
    "(Intuvora -> its sound in that script), never letter by letter; keep a real acronym (LG, HDFC) in English "
    "capitals.\n"
    "- For English, keep the Latin letters but in normal capitalisation (INTUVORA -> Intuvora).\n"
    "Return every name exactly once, with the original spelling unchanged in `original`."
)
SPOKEN_SCHEMA = {
    "type": "object",
    "properties": {"names": {"type": "array", "items": {
        "type": "object",
        "properties": {"original": {"type": "string"}, "spoken": {"type": "string"}},
        "required": ["original", "spoken"], "additionalProperties": False}}},
    "required": ["names"],
    "additionalProperties": False,
}


def make_extractor(settings: Settings) -> CallExtractor | None:
    return CallExtractor(settings.anthropic_api_key) if settings.anthropic_api_key else None
