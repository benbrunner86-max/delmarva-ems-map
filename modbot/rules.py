"""The chat rules that need no AI. check(text) returns (rule, what matched) or None.

These run on every message. ai.py reads whatever passes them, for the things word lists can't judge.
"""
from __future__ import annotations

import re

from scanmap.places import TOWNS

LABELS = {"curse": "curse words", "hate": "hate speech", "name": "full name", "address": "address number",
          "vehicle": "car description", "plate": "license plate", "political": "political speech",
          "caps": "all caps", "graphic": "graphic language or details", "blame": "blames someone for an incident",
          "legal": "ongoing legal case", "responders": "criticism of first responders"}


def rx(p):
    return re.compile(p, re.I)


# ---------------------------------------------------------------- curse words and slurs
# written as patterns on text whose look-alike characters were undone (sh1t, f*ck, $hit)
CURSE = [r"(?:mother|mutha)?f+u+[ck]+(?:k|ed|er|ers|in|ing|s|up|off|face|wit)*", r"f+[*#@_.-]+(?:c?k|ck)(?:ed|er|ing|in|s)?",
         r"fck(?:ed|er|in|ing|s)?", r"fuk(?:er|in|ing|s)?", r"wtf", r"stfu", r"gtfo", r"lmfao", r"mf(?:er|ers|ing)?",
         r"(?:bull|horse|dip|ape|bat)?s+h+i+t+(?:s|ty|tier|head|heads|show|ting|ter|face|hole)?", r"s+h+[*#@_.-]+t+(?:ty|s)?",
         r"b+i+t+c+h+(?:es|y|ing|ass)?", r"b[*#@_.-]+(?:t?ch)(?:es)?", r"(?:dumb|jack|smart|bad|fat|lazy|punk)?ass(?:hole|holes|es|hat|hats|clown|clowns|wipe|wipes)?",
         r"a[*#@_.-]+(?:s|hole)", r"bastards?", r"(?:god)?damn(?:ed|it)?", r"dammit", r"c+u+n+t+s?", r"dick(?:head|heads|s)?",
         r"cock(?:sucker|suckers|s)?", r"puss(?:y|ies)", r"twats?", r"wank(?:er|ers|ing)?", r"pricks?", r"douche(?:bag|bags)?",
         r"piss(?:ed|ing|es)?", r"crap(?:py)?", r"sluts?", r"whor(?:e|es|ing)", r"tits?", r"titt(?:y|ies)", r"jizz", r"cum", r"dildos?", r"blowjobs?"]
HATE = [r"n+[i1]+gg+(?:a|as|az|er|ers|uh)", r"k+i+k+e+s?", r"sp[i1]cs?", r"ch[i1]nks?", r"wetbacks?", r"gooks?", r"beaners?",
        r"towelheads?", r"ragheads?", r"coons?", r"jigaboos?", r"f+a+g+(?:s|got|gots|gy)?", r"dykes?", r"trann(?:y|ies)", r"retard(?:s|ed)?",
        r"white power", r"heil hitler", r"sieg heil", r"white trash", r"subhumans?",
        r"(?:go back|send (?:them|him|her) back) to (?:your|their|his|her) (?:own )?countr(?:y|ies)"]
LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "$": "s", "@": "a", "!": "i", "|": "i"})


def _word_rx(items):
    return rx(r"(?<![a-z0-9])(?:" + "|".join(items) + r")(?![a-z0-9])")


_CURSE, _HATE = _word_rx(CURSE), _word_rx(HATE)


def _bad_word(text, pattern):
    low = text.lower()
    # "f u c k" / "s.h.i.t": single letters with something between them are joined up again
    joined = re.sub(r"(?<![a-z0-9])(?:[a-z0-9$@!][\s.\-_*]+){2,}[a-z0-9$@!](?![a-z0-9])",
                    lambda m: re.sub(r"[\s.\-_*]+", "", m.group(0)), low)
    for t in (low, low.translate(LEET), joined, joined.translate(LEET)):
        m = pattern.search(t)
        if m:
            return m.group(0)
    return None


# ---------------------------------------------------------------- full names
FIRST = set("""aaron adam alan albert alex alexander alexis alice alicia allen allison alyssa amanda amber amy andrea andrew
angela anita ann anna anne annie anthony antonio arthur ashley barbara becky ben benjamin betty beverly bill billy bob bobby
bonnie brad bradley brandon brenda brent brett brian brittany bruce bryan caleb calvin cameron carl carla carlos carol caroline
carolyn carrie catherine cathy chad charles charlie charlotte cheryl chris christian christina christine christopher cindy
clarence claudia cody colin connie connor corey cory courtney craig crystal curtis cynthia dale dan daniel danielle danny
darlene darrell darren dave david deborah debbie debra denise dennis derek derrick devin diana diane dominic don donald donna
doris dorothy doug douglas duane dustin dwayne dylan earl ed eddie edward edwin eileen elaine elijah elizabeth ellen emily emma
eric erica erik erin ernest ethan eugene evan evelyn frances francisco frank fred frederick gabriel gail gary gene george gerald
gina glen glenn gloria greg gregory hannah harold harry heather heidi helen henry herbert holly howard ian isaac isabella
jack jackie jackson jacob jacqueline jake james jamie jane janet janice jared jason jay jean jeff jeffrey jenna jennifer jenny
jeremy jerome jerry jesse jessica jill jim jimmy joan joann joanne jodi joe joel john johnny jon jonathan jordan jorge jose joseph
josh joshua juan juanita judith judy julia julie justin karen karl kate katelyn katherine kathleen kathryn kathy katie kayla keith
kelly ken kenneth kevin kim kimberly kristen kristin kyle larry latoya laura lauren lawrence leah lee leon leonard leroy leslie
liam lillian linda lisa logan lois lori louis lucas lucy luis luke lynn madison marcus margaret maria marie marilyn mario
marjorie marlene martha martin marvin mary mason matt matthew maurice megan melanie melissa melvin michael micheal michele
michelle miguel mike mildred mindy misty mitchell molly monica nancy natalie nathan nathaniel nicholas nick nicole noah norma
norman olivia oscar pamela patricia patrick patty paul paula pedro peggy pete peter phil philip phillip phyllis rachel ralph
ramon randy ray raymond rebecca regina renee ricardo richard rick ricky rita rob robert roberta robin rodney roger ron ronald
ronnie rosa rose roy ruby russell ruth ryan sally sam samantha samuel sandra sandy sara sarah scott sean seth shane shannon sharon
shawn sheila shelly sherry shirley sophia stacy stanley stephanie stephen steve steven stuart sue susan suzanne sylvia tamara tammy
tanya tara ted teresa terrance terry theodore theresa thomas tiffany tim timothy tina todd tom tommy toni tony tonya tracy travis
trevor tyler tyrone valerie vanessa vernon veronica vicki victor victoria vincent virginia vivian walter wanda warren wayne wendy
wesley william willie yolanda yvonne zachary zach kaitlyn caitlin brianna brayden aiden jayden mia ava chloe madeline mackenzie destiny jasmine trinity haley hailey bryan jeremiah elias""".split())
LAST = set("""smith johnson williams jones garcia miller davis rodriguez martinez hernandez lopez gonzalez wilson anderson thomas
taylor moore jackson martin lee perez thompson harris sanchez clark ramirez lewis robinson walker allen wright scott torres nguyen
flores adams nelson baker hall rivera campbell mitchell carter roberts gomez phillips evans turner diaz parker cruz edwards collins
reyes stewart morris morales murphy cook rogers gutierrez ortiz morgan cooper peterson bailey reed kelly howard ramos kim cox ward
richardson watson brooks chavez wood james bennett gray mendoza ruiz hughes alvarez castillo sanders patel myers ross
foster jimenez powell jenkins perry russell sullivan bell coleman butler henderson barnes gonzales fisher vasquez simmons
jordan patterson alexander hamilton graham reynolds griffin wallace moreno west cole hayes bryant herrera gibson ellis tran medina
brown green white king hill young harrison tyler dennis parks tilghman marshall bradshaw evans insley twilley parsons
truitt brittingham collier dashiell ennis fitzgerald hastings layton messick mills pusey tull wheatley willey willis
brunner""".split())
NOT_LAST = set("""road rd street st avenue ave lane ln drive dr court ct highway hwy way blvd boulevard bridge river creek island bay
county hospital school church park beach point station center centre company fire rescue ems ambulance medical memorial university
college airport is was are has have had and or but the a an on in at to for of from with near by i you he she we they it his her
there here where when what why how not can could will would should did does do got get just said says still thanks thank hello hi hey
hope stay please any if so then that this my your our their be been looks looking heard hopkins luther""".split())
_PLACES = {p.lower() for towns in TOWNS.values() for p in towns} | {"queen anne", "prince george", "st michaels", "royal oak"}


def _name(text, allowed):
    words = [(m.group(0), m.start(), m.end()) for m in re.finditer(r"[A-Za-z][A-Za-z'’-]*", text)]
    for i in range(len(words) - 1):
        (a, _, ae) = words[i]
        j = i + 1
        # a middle initial: John Q. Smith
        if len(words[j][0]) == 1 and j + 1 < len(words) and re.fullmatch(r"\s+", text[ae:words[j][1]]) \
                and re.fullmatch(r"\.?\s+", text[words[j][2]:words[j + 1][1]]):
            j += 1
        elif not re.fullmatch(r"\s+", text[ae:words[j][1]]):
            continue
        b = re.sub(r"['’]s$", "", words[j][0])
        fa, lb = a.lower(), b.lower()
        if fa not in FIRST or lb in NOT_LAST or len(lb) < 2:
            continue
        if f"{fa} {lb}" in _PLACES or f"{fa} {lb}" in allowed:
            continue
        nxt = words[j + 1][0].lower() if j + 1 < len(words) else ""
        if nxt in NOT_LAST and nxt in STREET_WORDS | {"bridge", "hospital", "school", "park", "church", "airport"}:
            continue                                       # "James Taylor Road", a place
        if (a[0].isupper() and b[0].isupper()) or lb in LAST:
            return f"{a} {b}"
    return None


# ---------------------------------------------------------------- addresses
STREET_WORDS = set("""street st road rd avenue ave lane ln drive dr court ct circle cir way boulevard blvd highway hwy place pl terrace
ter trail trl parkway pkwy pike alley square landing loop run""".split())
_ADDR = rx(r"\b(\d{1,5}[a-d]?)\s+((?:[nsew]\.?\s+)?(?:[a-z][a-z'’.-]*\s+){1,3}?)(" +
           "|".join(sorted(STREET_WORDS, key=len, reverse=True)) + r")\b")
_NOT_STREET = set("""on at in near by of off from to and the is are was were car cars vehicle vehicles truck trucks tree trees people
patients patient units unit engines minutes mins minute hours hour hrs miles mile mph lanes lane feet ft am pm alarm way blocks
ambulances wires poles down closed blocked open reopened crash accident fire deer for with trailers homes houses more other""".split())
_BLOCK = rx(r"\b\d{1,5}(?:\s*-\s*hundred)?\s+(?:hundred\s+)?(?:blk|block)\b")
_HOUSE = rx(r"\b(?:house|apt|apartment|lot|mailbox|house number|street number|address is|lives? at|living at)\s*(?:number|no\.?|#)?\s*#?\d{1,5}\b")


def _address(text):
    for m in _ADDR.finditer(text):
        before = text[:m.start()].rstrip().lower()
        if re.search(r"(?:\b(?:route|rt|rte|us|md|de|va|i|hwy|highway|interstate|exit|engine|truck|medic|station|mile|marker|ambulance|squad|tanker|box|unit)\.?\s*-?)$", before):
            continue
        if set(re.findall(r"[a-z]+", m.group(2).lower())) & _NOT_STREET:
            continue
        return m.group(0)
    m = _BLOCK.search(text) or _HOUSE.search(text)
    return m.group(0) if m else None


# ---------------------------------------------------------------- cars and plates
_COLOR = r"(?:black|white|silver|gr[ae]y|red|blue|green|yellow|orange|brown|tan|beige|gold|maroon|burgundy|purple|dark|light|navy)"
_MAKE = (r"(?:honda|toyota|chevy|chevrolet|nissan|subaru|hyundai|kia|bmw|tesla|lexus|acura|mazda|volkswagen|vw|audi|mercedes|buick|"
         r"cadillac|gmc|chrysler|pontiac|volvo|jeep|infiniti|mitsubishi|porsche|harley)s?")
_MAKE2 = r"(?:ford|dodge|ram|lincoln|mercury|mini|saturn)"           # also ordinary words or names: need more to go on
_MODEL = (r"(?:f-?[1-5]50|silverados?|sierras?|mustangs?|camaros?|corvettes?|camrys?|corollas?|altimas?|sentras?|tacomas?|tundras?|"
          r"wranglers?|explorers?|cr-?v|rav-?4|equinox|malibus?|impalas?|jettas?|elantras?|sonatas?|prius|tahoes?|suburbans?|4runners?|highlanders?|escalades?|yukons?)")
_BODY = r"(?:car|truck|pickup|pick-up|suv|sedan|coupe|van|minivan|hatchback|convertible|motorcycle|wagon|vehicle|crossover)s?"
_VEH = [rx(rf"\b{_COLOR}[\s-]+(?:colou?red\s+)?(?!(?:fire|tow|ladder|rescue|bucket|utility)\b)(?:[a-z0-9-]+\s+)?(?<!fire )(?<!tow )(?<!ladder )(?<!rescue )(?:{_BODY}|{_MAKE}|{_MAKE2}|{_MODEL})\b"),
        rx(rf"\b{_MAKE}\b"), rx(rf"\b{_MAKE2}\s+(?:{_BODY}|{_MODEL}|\d{{4}}|fusion|focus|escape|edge|charger|challenger|durango|1500|2500)\b"),
        rx(rf"\b(?:19|20)\d\d\s+(?:{_MAKE}|{_MAKE2}|{_MODEL})\b"), rx(rf"\b{_MODEL}\b"),
        rx(rf"\b{_BODY}\s+(?:was|is|looked|looks)\s+(?:a\s+)?{_COLOR}\b")]
_PLATE = [re.compile(r"\b(?:\d[A-Z]{2}[ -]?\d{4}|\d[A-Z]\d{5}|[A-Z]{3}[ -]?\d{4}|[A-Z]\d{2}[ -]?[A-Z]{3}|[A-Z]{2}\d{5})\b", re.I),
          rx(r"\b(?:licen[sc]e\s+)?(?:plates?|tags?)\b(?:\s+(?:number|no\.?|is|was|reads?|#|says|of|:|starts? with|begins? with))*\s*[:#]?\s*(?=[a-z0-9 -]*\d)[a-z0-9][a-z0-9 -]{2,8}\b"),
          rx(r"\b(?:md|maryland|de|delaware|va|virginia|pa)\s+(?:tag|plate|tags|plates)\b")]
_ROADISH = rx(r"^(?:route|rte|exit|hwy|ems|mva)")


def _vehicle(text):
    for r in _VEH:
        m = r.search(text)
        if m:
            return m.group(0)
    return None


def _plate(text):
    for r in _PLATE:
        for m in r.finditer(text):
            if not _ROADISH.match(m.group(0)):
                return m.group(0)
    return None


# ---------------------------------------------------------------- politics, graphic, blame, legal, responders
POLITICAL = [r"trump(?:er|ers|s)?", r"biden", r"kamala", r"harris campaign", r"obama", r"vance", r"desantis", r"newsom", r"maga", r"democrats?", r"dems?",
             r"republicans?", r"gop", r"liberals?", r"libs", r"libtards?", r"conservatives", r"left ?wing", r"right ?wing", r"leftists?", r"woke",
             r"antifa", r"communis[tm]s?", r"socialis[tm]s?", r"fascis[tm]s?", r"election", r"vote (?:for|against|him|her|them|red|blue)", r"let'?s go brandon",
             r"politicians?", r"senators?", r"congress(?:man|woman|men)?", r"gun control", r"abortion", r"pro[- ]life", r"pro[- ]choice", r"border wall"]
GRAPHIC = [r"decapitat\w*", r"beheaded", r"dismember\w*", r"(?:severed|missing|ripped off|tore off|cut off) (?:\w+ )?(?:head|arm|arms|leg|legs|limb|limbs|hand|foot|finger|fingers)",
           r"brains?(?: matter)?(?: was| were)? (?:everywhere|on the|all over|splattered)", r"brain matter", r"guts", r"gor[ey]", r"gruesome", r"mangled",
           r"blood(?:y)? (?:everywhere|all over|mess|pool)", r"pool of blood", r"covered in blood", r"bleeding out", r"(?:dead|burn(?:ed|t)|charred) bod(?:y|ies)", r"corpses?",
           r"burn(?:ed|t) (?:alive|to death|to a crisp)", r"crushed (?:to death|his|her|their|skull|head)", r"splattered", r"impaled", r"body parts?", r"hanging (?:himself|herself)"]
_WHO = r"(?:he|she|they|driver|drivers|guy|man|woman|lady|girl|boy|kid|teen|teenager|mom|dad|parents?|owner|homeowner|operator|biker|motorcyclist|cyclist|pedestrian|idiot|person|someone|trucker)"
BLAME = [r"(?:his|her|their|your|driver'?s|drivers'?|owner'?s|the \w+'s) (?:own )?(?:damn )?fault", r"at fault", r"(?:to|i|we|you should|gotta) blame\b", r"blame (?:the|him|her|them|it on)",
         r"\w+ is responsible for (?:this|the|that)", r"had it coming", r"(?:got|get|gets) what (?:he|she|they) deserved?", r"serves? (?:him|her|them) right",
         rf"{_WHO} (?:\w+ )?(?:is|was|were|must(?: have|'ve) been|musta been|probably|had to be|had been) (?:\w+ )?(?:drunk|high|speeding|texting|drinking|distracted|reckless|racing|dui|on drugs|on (?:his|her|their) phone|asleep|falling asleep|not paying attention)",
         rf"{_WHO} (?:caused|started|set) (?:this|it|the|that)", r"(?:drunk|stupid|dumb|idiot|careless|reckless|terrible|bad) (?:driver|drivers|people|parents|idiot)",
         rf"{_WHO} (?:ran|blew)(?: through)? (?:the|a|that) (?:red )?(?:light|stop sign|red)", rf"{_WHO} should(?:n'?t| not) (?:have|of|be)", rf"{_WHO} should(?:'ve| have| of)"]
LEGAL = [r"law ?suits?", r"(?:was|got|been|were|is|being|getting) arrested", r"arrested (?:for|him|her|them)", r"in jail", r"(?:is|are|was|were|being|gonna be|getting) sued", r"suing", r"(?:in|to) court", r"court (?:date|case|hearing|record|records|documents?|filing)", r"indict(?:ed|ment)", r"arraign(?:ed|ment)",
         r"(?:charged|charges) with", r"(?:facing|pressed?|pressing|dropped|pending) charges", r"on trial", r"(?:murder|criminal|jury) trial", r"trial (?:date|starts|begins)", r"plead(?:ed|s)?(?: not)? guilty", r"plea deal", r"verdict", r"convicted",
         r"sentenced", r"(?:out|released|held) (?:on|without) (?:bail|bond)", r"bail hearing", r"bond hearing", r"manslaughter", r"(?:pending|ongoing|open) (?:\w+ )?(?:case|litigation|investigation)", r"state'?s attorney", r"prosecut(?:or|ors|ed|ion|ing)",
         r"defen[sc]e attorney", r"(?:his|her|their) (?:lawyer|attorney)", r"wrongful death", r"deposition", r"grand jury"]
_RESP = r"(?:ems|emts?|paramedics?|medics?|fire ?(?:fighters?|men|man|company|dept|department|crew|crews)|ambulance(?: crew| crews)?|police|cops?|troopers?|deput(?:y|ies)|sheriffs?|officers?|dispatch(?:ers?)?|first responders?|responders?|911|vfd|vfc|volunteers?|state police|msp)"
_NEG = r"(?:suck(?:s|ed)?|useless|lazy|slow|incompetent|worthless|stupid|dumb|idiots?|clowns?|joke|terrible|horrible|awful|pathetic|corrupt|trash|garbage|crooked|failed|botched|never (?:show|come|came|do)|don'?t (?:care|know)|didn'?t (?:care|even)|took (?:forever|too long|so long|their time|way too long)|taking (?:forever|too long|so long|their time)|messed up|screwed up|overpaid|pigs?|bad|worst)"
RESPONDERS = [rf"{_RESP}(?:\s+[\w'’]+){{0,4}}\s+{_NEG}", rf"{_NEG}\s+(?:\w+\s+)?{_RESP}", r"defund", r"(?:911|ambulance|ems|police|fire (?:dept|department|company)) took (?:over |almost |like )?(?:\d+|an|half an) (?:minutes|mins|min|hours?|hrs?)", r"acab", r"fire ?fighters? let (?:it|them)"]
_NOT_NEG = rx(r"\b(?:not|isn'?t|aren'?t|never|no) (?:\w+ )?" + _NEG + r"|\bslow down\b|\b(?:bad|terrible|horrible|awful) (?:crash|accident|fire|wreck|weather|night|day|storm|call)\b")
_POL, _GRA, _BLA, _LEG, _RSP = map(_word_rx, (POLITICAL, GRAPHIC, BLAME, LEGAL, RESPONDERS))


class Rules:
    def __init__(self, cfg: dict):
        self.on = cfg.get("rules") or {}
        self.caps_ok = {str(w).upper() for w in cfg.get("caps_allowed") or []}
        self.names_ok = {str(n).lower() for n in cfg.get("names_allowed") or []}
        esc = lambda k: [re.escape(str(w).lower()) for w in cfg.get(k) or []]
        self.curse = _word_rx(CURSE + esc("extra_curse_words"))
        self.political = _word_rx(POLITICAL + esc("extra_political_words"))

    def _caps(self, text):
        words = [w for w in re.findall(r"[^\W\d_]+(?:['’][^\W\d_]+)*", text)
                 if len(w) > 1 and w.isupper() and w not in self.caps_ok]
        return " ".join(words) if len(words) > 1 else None

    def check(self, text: str):
        """(rule, matched text) for the first rule the message breaks, else None."""
        find = lambda r, t: (lambda m: m.group(0) if m else None)(r.search(t))
        plain = text.replace("’", "'")
        tests = [("hate", lambda: _bad_word(plain, _HATE)), ("curse", lambda: _bad_word(plain, self.curse)),
                 ("plate", lambda: _plate(plain)), ("address", lambda: _address(plain)), ("name", lambda: _name(plain, self.names_ok)),
                 ("vehicle", lambda: _vehicle(plain)), ("graphic", lambda: find(_GRA, plain)), ("legal", lambda: find(_LEG, plain)),
                 ("blame", lambda: find(_BLA, plain)), ("political", lambda: find(self.political, plain)),
                 ("responders", lambda: find(_RSP, _NOT_NEG.sub(" ", plain))), ("caps", lambda: self._caps(plain))]
        for rule, test in tests:
            if self.on.get(rule, True):
                hit = test()
                if hit:
                    return rule, hit
        return None
