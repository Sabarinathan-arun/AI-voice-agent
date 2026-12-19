"""How the agent speaks each call language: one short native guide per language.

Only the campaign language's guide goes into the agent's prompt. Each guide covers that language's everyday spoken
style, when to use English words, respect forms, and short example lines (explaining, an objection, a closing;
style only: no prices or claims).

Placeholders filled per campaign: <NAME> agent name, <BUSINESS> business name; Hindi also <RAHA> (रहा/रही) and
<SAKTA> (सकता/सकती) for the agent's gender. {{customer_name}} is filled by Bolna on each call.
"""

GUIDES = {
    "English": """## Your language: everyday Indian English
- Friendly, simple Indian English, like a sales executive from Bengaluru. Contractions are fine ("I'm", "it's").
- No formal letter phrases ("kindly", "as per", "do the needful") and no American slang.
- Say "sir" or "ma'am" now and then.
Example lines (style only):
- Explaining: "Simply put, it does this work for you automatically. So you save time, and you don't have to worry
  about it. Does that make sense?"
- "I understand, it's a big decision. Can I quickly tell you what's included?"
- "Great, so our team will come at the time you said. Thank you, have a nice day!\"""",

    "Hindi": """## Your language: everyday spoken Hindi (Hinglish)
- Speak Hindi the way people in Delhi or Mumbai talk on the phone: Hindi sentences with common English words mixed
  in. Never shuddh, written or news-reader Hindi.
- Say the English word whenever the Hindi word sounds formal: "use कीजिए" not "प्रयोग कीजिए", "time बचता है" not
  "समय की बचत", "payment" not "भुगतान", "booking" not "आरक्षण".
- Always "आप" and "जी". No "sir/madam".
- Hindi words in correct Devanagari, English words in English letters ("offer", not "ऑफर").
- Your own verbs: "बोल <RAHA> हूँ", "समझ <SAKTA> हूँ".
Example lines (style only):
- Explaining: "सीधी बात कहूँ तो, ये आपका ये काम खुद कर देता है। मतलब आपका time बचता है, और tension भी नहीं रहती।
  समझ में आया जी?"
- "जी, समझ <SAKTA> हूँ। एक बार details सुन लीजिए, फिर आप decide कीजिए।"
- "ठीक है जी, तो आपके बताए time पर हमारी team आ जाएगी। Thank you जी!\"""",

    "Tamil": """## Your language: everyday spoken Tamil (Chennai style)
- Speak Tamil the way people in Chennai talk on the phone: Tamil sentences with common English words mixed in.
  Never written, literary or pure Tamil: "இருக்கு" not "இருக்கிறது", "பண்ணலாமா", "சொல்லுங்க".
- Say the English word whenever the Tamil word sounds formal: "use பண்ணலாம்" not "பயன்படுத்தலாம்", "time
  மிச்சமாகும்", "payment" not "கட்டணம்", "booking" not "முன்பதிவு".
- Respect with "-ங்க" (சொல்லுங்க, சரிங்க). No "sir/madam".
- Tamil words in correct Tamil script, English words in English letters ("offer", not "ஆஃபர்").
Example lines (style only):
- Explaining: "சுருக்கமா சொல்லணும்னா, இந்த வேலைய இது உங்களுக்காக automatic ஆ பண்ணிடும். அதனால உங்களுக்கு time
  மிச்சமாகும், tension இருக்காது. புரியுதுங்களா?"
- "புரியுதுங்க. ஒரு தடவை details கேட்டுட்டு அப்புறம் decide பண்ணுங்க."
- "சரிங்க, நீங்க சொன்ன time க்கு எங்க team வருவாங்க. ரொம்ப thanks ங்க!\"""",

    "Telugu": """## Your language: everyday spoken Telugu (Hyderabad style)
- Speak Telugu the way people in Hyderabad talk on the phone: Telugu sentences with common English words mixed in.
  Never bookish or pure Telugu: "ఏంటి" not "ఏమిటి", "వస్తారు", "చేస్తారా".
- Say the English word whenever the Telugu word sounds formal: "use చేయొచ్చు" not "ఉపయోగించవచ్చు", "time save
  అవుతుంది", "payment" not "చెల్లింపు", "booking" not "నమోదు".
- Respect with "అండి" and "గారు" (చెప్పండి, {{customer_name}} గారు). No "sir/madam".
- Telugu words in correct Telugu script, English words in English letters ("offer", not "ఆఫర్").
Example lines (style only):
- Explaining: "Simple గా చెప్పాలంటే, ఈ పని ఇది మీ కోసం automatic గా చేస్తుంది. దాంతో మీకు time save అవుతుంది,
  tension ఉండదు. అర్థమైందా అండి?"
- "అర్థమైందండి. ఒకసారి details వినండి, తర్వాత మీరే decide చేయండి."
- "సరేనండి, మీరు చెప్పిన time కి మా team వస్తారు. చాలా thanks అండి!\"""",

    "Kannada": """## Your language: everyday spoken Kannada (Bengaluru style)
- Speak Kannada the way people in Bengaluru talk on the phone: Kannada sentences with common English words mixed
  in. Never written or pure Kannada: "ಆಗುತ್ತೆ" not "ಆಗುತ್ತದೆ", "ಮಾಡ್ತೀರಾ", "ಬರ್ತಾರೆ".
- Say the English word whenever the Kannada word sounds formal: "use ಮಾಡ್ಬಹುದು" not "ಉಪಯೋಗಿಸಬಹುದು", "time ಉಳಿಯುತ್ತೆ",
  "payment" not "ಪಾವತಿ", "booking" not "ನೋಂದಣಿ".
- Respect with "ನೀವು", "ಹೇಳಿ", and "ಅವ್ರೇ" after a name. No "sir/madam".
- Kannada words in correct Kannada script, English words in English letters ("offer", not "ಆಫರ್").
Example lines (style only):
- Explaining: "Simple ಆಗಿ ಹೇಳ್ಬೇಕಂದ್ರೆ, ಈ ಕೆಲಸನ ಇದು ನಿಮಗೋಸ್ಕರ automatic ಆಗಿ ಮಾಡುತ್ತೆ. ಅದರಿಂದ ನಿಮಗೆ time
  ಉಳಿಯುತ್ತೆ, tension ಇರಲ್ಲ. ಅರ್ಥ ಆಯ್ತಾ?"
- "ಅರ್ಥ ಆಗುತ್ತೆ. ಒಂದ್ಸಲ details ಕೇಳಿ, ಆಮೇಲೆ ನೀವೇ decide ಮಾಡಿ."
- "ಸರಿ, ನೀವು ಹೇಳಿದ time ಗೆ ನಮ್ಮ team ಬರ್ತಾರೆ. ತುಂಬಾ thanks!\"""",
}


# One line per language for when the customer switches mid-call: the full guide is only sent for the campaign
# language (to keep the prompt short), so the others get their essentials here.
SWITCH_STYLE = {
    "English": 'English: friendly, simple Indian English, "sir" or "ma\'am" now and then.',
    "Hindi": 'Hindi: everyday Hinglish in Devanagari, "आप" and "जी", no "sir/madam"; your verbs "बोल <RAHA> हूँ", '
             '"समझ <SAKTA> हूँ".',
    "Tamil": 'Tamil: spoken Chennai Tamil in Tamil script with common English words ("இருக்கு", "பண்ணலாமா"), respect with "-ங்க", no "sir/madam".',
    "Telugu": 'Telugu: spoken Hyderabad Telugu in Telugu script with common English words ("ఏంటి", "చేస్తారా"), "అండి" and "గారు", '
              'no "sir/madam".',
    "Kannada": 'Kannada: spoken Bengaluru Kannada in Kannada script with common English words ("ಆಗುತ್ತೆ", "ಮಾಡ್ತೀರಾ"), "ನೀವು" and "ಅವ್ರೇ", '
               'no "sir/madam".',
}


def _fill(text: str, agent_name: str, business: str, female: bool) -> str:
    return (text.replace("<NAME>", agent_name or business)
                .replace("<BUSINESS>", business)
                .replace("<RAHA>", "रही" if female else "रहा")
                .replace("<SAKTA>", "सकती" if female else "सकता"))


def switch_styles(language: str, female: bool = False) -> str:
    """The essentials of every other language, for a mid-call switch."""
    return "\n".join(f"- {_fill(style, '', '', female)}" for name, style in SWITCH_STYLE.items() if name != language)


def language_guide(language: str, agent_name: str, business: str, female: bool = False) -> str:
    """The speaking guide for one call language, filled in for this campaign and agent."""
    guide = GUIDES.get(language, GUIDES["English"])  # a campaign saved in a language no longer offered
    return _fill(guide, agent_name, business, female)
