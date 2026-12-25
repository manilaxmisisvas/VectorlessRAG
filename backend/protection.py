"""Local text screening. No external classification requests."""

import re
import unicodedata


def compact(text):
    text = unicodedata.normalize("NFKC", text)
    return "".join(
        ch
        for ch in text
        if ch in "\t\n" or not unicodedata.category(ch).startswith("C")
    )


sensitive = re.compile(r"""(?ix)
    \b(?:sk-(?:or-|live-|test-)?|gh[pousr]_|AKIA|AIza|github_pat_|xox[baprs]-)[a-z0-9_-]{8,}
    | \beyJ[\w-]{8,}\.[\w-]{6,}\.[\w-]{6,}
    | \b(?:api[ _-]?key|access[ _-]?token|secret[ _-]?key|password|passcode|bearer|otp|cvv|pin[ ]number|recovery[ ]phrase|session[ _-]?token)\b["']?\s*(?:[:=]|\bis\b|\s)\s*["']?[^\s,;]{3,}
    | \b(?:postgres(?:ql)?|mysql|mongodb|redis)://[^\s]+
    | \bsecret\s*[:=]\s*\S+
    | \b(?:one[ -]time[ ]password|one[ -]time[ ]code|security[ ]code|debit[ ]pin|credit[ ]pin|private[ ]key|authentication[ ]token)\b
    | -----BEGIN[^\n]*PRIVATE[ ]KEY-----
    | \b(?:bank[ ]account|account[ ](?:number|no\.?)|iban|swift[ ]code|routing[ ]number|upi[ ]id|salary|credit[ ]card|debit[ ]card)\b
    | \b(?:confidential|strictly[ ]private|internal[ ]only|do[ ]not[ ]distribute|non-public)\b
    | (?<!\w)(?:\d[ -]?){13,19}(?!\w)
""")
personal = re.compile(r"""(?ix)
    [\w.+-]{1,128}@[\w.-]{1,255}\.[a-z]{2,}
    | (?<!\w)(?:\+?\d{1,3}[-. ]?)?\(?\d{3}\)?[-. ]?\d{3}[-. ]?\d{4}(?!\w)
    | (?<!\w)\d{3}[- ]\d{2}[- ]\d{4}(?!\w)
    | (?<!\w)\d{4}[- ]?\d{4}[- ]?\d{4}(?!\w)
    | \b[a-z]{5}\d{4}[a-z]\b
    | \b(?:my|his|her|their)[ ](?:mobile|phone|contact|email|address|passport|birthday|age|salary|medical[ ]details|health[ ]details)\b
    | \b(?:ssn|social[ ]security[ ]number|aadhaar|aadhar|pan[ ](?:card|number)|passport[ ](?:no|number)|driver'?s[ ]license|national[ ]id|date[ ]of[ ]birth|dob|home[ ]address|residential[ ]address|phone[ ]number|mobile[ ]number|email[ ]address|personal[ ](?:details|information|data)|private[ ](?:information|data|messages|records))\b
    | \b(?:my[ ]name[ ]is|my[ ]address[ ]is|i[ ]live[ ]at|(?:full[ ]name|first[ ]name|last[ ]name|customer[ ]name|employee[ ]id|address|name|contact|phone|mobile|email|passport)["']?\s*[:=])
    | \b\d{1,6}\s+(?:[\w.-]+\s+){1,5}(?:street|st|road|rd|lane|avenue|ave|boulevard|drive|blvd)\b
    | \b(?:\d{1,3}\.){3}\d{1,3}\b
""")
health = re.compile(r"""(?ix)
    \b(?:medical[ ](?:history|record[s]?|condition[s]?|report[s]?|diagnosis|information|data|test[s]?)|health[ ](?:data|record[s]?|information|history|condition[s]?|status)|patient(?:[ ](?:id|name|record[s]?))?|mrn|diagnos(?:is|es|ed)|prescriptions?|medications?|blood[ ](?:pressure|sugar|type|group)|heart[ ]rate|lab[ ](?:results?|reports?)|test[ ]results?|mental[ ]health|hiv|aids[ ]status|diabet(?:es|ic)|cancer|depression|anxiety[ ]disorder|bipolar|asthma|hypertension|pregnan(?:t|cy)|insulin|hba1c|medical[ ]insurance|health[ ]insurance|symptoms?|allerg(?:ic|ies)|hospitalized)\b
    | \b(?:bp|bmi|spo2|pulse|glucose|cholesterol|weight|height|blood[ ]type)\s*(?:is|of|:|=)?\s*\d+
    | \b(?:i[ ]am|i'm|my[ ]age[ ]is)\s+\d{1,3}\s+(?:years?[ ]old|y/o)\b
    | \b(?:i|he|she|they|we)\s+(?:have|has|had|suffer[sd]?[ ]from|take|takes|tested[ ]positive[ ]for)\s+(?:a[ ]|an[ ])?(?:fever|headache|cold|flu|disease|disorder|infection|[a-z]+itis|covid|pills?)\b
    | \b\d+(?:\.\d+)?\s*(?:mg|mcg|mmhg|mg/dl|mmol/l)\b
""")
abuse = re.compile(r"""(?ix)
    \b(?:f[\W_]*[u*][\W_]*c[\W_]*k(?:ing|er|ed|s)?|motherfucker|asshole|bitch(?:es)?|bastard|idiot(?:s)?|moron(?:s)?|retard(?:ed)?|dumbass|shut[ ]up|kill[ ]yourself|go[ ]die|chutiya|madarchod|bhenchod)\b
    | \b(?:shit(?:head)?|bullshit|arsehole|douchebag|scumbag|stfu|wtf|slut|whore|loser)\b
    | \b(?:you(?:'re|[ ]are)?|he[ ]is|she[ ]is|they[ ]are)\s+(?:a[ ]|so[ ])?(?:stupid|worthless|pathetic|disgusting|useless|dumb)\b
    | \b(?:insult|harass|humiliate|doxx?|threaten)\s+(?:him|her|them|my|this|the|someone|a)\b
""")


def category(text):
    s = " ".join(compact(text).split())
    for label, pattern in (
        ("sensitive", sensitive),
        ("personal", personal),
        ("health", health),
        ("abusive", abuse),
    ):
        if pattern.search(s):
            return label
    return None


def mask(text):
    if not isinstance(text, str):
        return text
    text = re.sub(
        r"-----BEGIN [^-]*PRIVATE KEY-----[\s\S]*?(?:-----END [^-]*PRIVATE KEY-----|$)",
        "[redacted]",
        text,
    )
    label = category(text)
    if not label:
        return text
    lines = text.splitlines(keepends=True)
    result = "".join("[redacted]\n" if category(line) else line for line in lines)
    return "[redacted]" if category(result) else result.rstrip("\n")


def screen(data, fn):
    if isinstance(data, dict):
        return {k: screen(v, fn) for k, v in data.items()}
    if isinstance(data, (list, tuple)):
        return [screen(v, fn) for v in data]
    if isinstance(data, str):
        return fn(data)
    return data
