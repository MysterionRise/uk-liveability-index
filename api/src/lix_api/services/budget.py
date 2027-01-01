"""What somebody can pay for a home, read from how they describe themselves (#572).

"About £320,000 to buy" in the welcome card was used in half of the rankings, for it was up to
the model to think of it. The amount is read here by its words, so that one description gives one
limit each time, with a model and without.

Words of a budget beside an amount settle it, whoever the person is and whatever else the
sentence names: "I am a nurse with a budget of £200,000", "max £900 a month, near a train
station". They do not where the amount is said of something else: "a £50,000 budget for an
extension", "nursery up to £1,500 a month", "a mortgage of £280,000", "flats here go for
£400,000". An amount that no such word is beside counts only where its clause has nothing in it
but a home and its price: a wrong limit hides places that would do, and one that is missed is
still in the description for the model to read. Euros are none, for nothing is converted and
Ireland has no prices.
"""

import re
import unicodedata
from collections.abc import Iterable, Iterator, Mapping, Sequence
from itertools import islice
from typing import NamedTuple

from lix_api.models import Condition

HOUSE_PRICE, PRIVATE_RENT = "indicator:house_price", "indicator:private_rent"
# What a budget can be of, and the figures that can be one: £ for a home, £ a month for a rent.
# The same numbers are in web/lib/state.ts
RANGES = {HOUSE_PRICE: (30_000, 10_000_000), PRIVATE_RENT: (100, 20_000)}
# "£320,000" by itself is what a home may cost from here on: less can be a salary
SURELY_A_HOME = 150_000
# "Our budget is £90,000" can be for a van: below this the home has to be named
SOME_HOME = 100_000
# "A £5m budget" is one at work
A_PALACE = 3_000_000
# A description is no longer, and nobody names more amounts in one
LONGEST, MOST_AMOUNTS = 500, 20

_ABROAD = (
    "euros?|eur|dollars?|usd|aud|cad|nzd|hkd|sgd|francs?|chf|sek|nok|dkk|kron(?:er|or|a|e)|pln|zl"
    "|zł|zloty(?:ch)?|dirhams?|aed|rupees?|inr|yen|jpy|yuan|rmb|lira|try|rand|zar|naira|ngn"
)
_AMOUNT = re.compile(
    rf"(?P<sign>[£€$¥₹₩₺₽₴₦₱฿]|(?<!\w)(?:gbp|{_ABROAD})(?!\w))?\s?"
    r"(?P<number>\d{1,3}(?:,\d{3})+|(?<=£)\d{1,3}(?: \d{3})+|\d{1,3}(?: \d{3})* 000"
    r"|\d{1,9}(?:\.\d{1,3})?)"
    r"(?:\s?(?P<times>k|m|mil|mill?ion|miliwn|thousand|grand|mile))?(?:(?=pcm|pm|pw|gbp)|(?!\w))",
)
_TIMES = {"k": 1e3, "thousand": 1e3, "grand": 1e3, "mil": 1e3, "mile": 1e3, "m": 1e6,
          "million": 1e6, "milion": 1e6, "miliwn": 1e6}  # fmt: skip
_A_YEAR = re.compile(
    r"\b(?:in|since|from|until|til|till|by|spring|summer|autumn|winter) (?:19|20)\d\d$"
)
_FOREIGN = re.compile(rf"^\s?(?:[€$¥₹]|(?:{_ABROAD})(?!\w))")
_POUNDS = re.compile(r"^\s?(?:pounds?|quid|gbp|sterling|punnoedd|bunnoedd|punnd|punt|bpunt)(?!\w)")
# Between the two ends of a range: "£280-320k", "£250,000 to £300,000"
_RANGE = re.compile(r"\s?(?:-|–|—|/|to|and|i|gu|go)\s?")
# A clause ends at a stop or a comma that is in no number, and at a word that joins two
_CLAUSE = re.compile(
    r"[;!?()&\n]|[.,](?!\d)|\s[-–—]\s(?!#)|\b(?:and|but|or(?! (?:less|under|below|lower|so|there))"
    r"|so|if|because|since|plus|inc(?:l(?:uding)?)?(?! (?:all )?bills)|ond|os|agus|ach|ma)\b"
)
_DASH = re.compile(r"\s[-–—]\s")  # a stop behind the amount: "Budget - £330,000 - near the sea"
_SENTENCE = re.compile(r"[;!?\n]|\.(?!\d)")


def _any(*lists: str) -> str:
    return rf"(?<!\w)(?:{'|'.join(w for words in lists for w in words.split(', '))})(?!\w)"


def _words(*lists: str) -> re.Pattern[str]:
    return re.compile(_any(*lists))


# In English, then in Welsh, Gaelic and Irish without their accents
_HOME = _words(
    "houses?, (?<!care )homes, (?<!care )(?<!take )(?<!bring )(?<!from )(?<!at )home, flats?",
    "place, property, properties, apartments?, bungalows?, terraces?, semis?, semi-detached",
    r"detached, cottages?, maisonettes?, studio, townhouses?, room, (?:\d-)?beds?, bedrooms?",
    "bedders?, new[- ]builds?, housing, accommodation, somewhere, something, anywhere, anything",
    "ty, dy, tai, cartref, gartref, fflat, taigh, taighean, dachaigh, teach, ti, tithe, arasan",
)
# These settle it: what somebody can spend, in so many words
_BUDGET = _words(
    "budgets?(?! (?:airline|hotel|gym|supermarket|holder|manager|meeting|cut)s?), budget's",
    "budgeting, price range, (?:price|rent|upper|spending|top) limit, ceiling, price cap",
    "(?:max|maximum|highest|top|limit|our limit|my limit)(?: price| rent| spend| cost)?(?: is|'s)",
    "(?:max|maximum|highest|top|upper) (?:house |purchase |monthly )?(?:price|rent|spend)",
    "(?:price|rent) (?:max|maximum)",
    "most (?:we|i) can, as far as (?:we|i) can",
    "cyllideb, gyllideb, chyllideb, buidseat, bhuidseat, buisead, bhuisead",
)
_SPEND = _words(
    "to spend, (?:happy|fine|ok) paying, spend(?:ing)? (?:up to|max(?:imum)?|at most)",
    "spending (?:about|around)",
    "affordable up to, afford",
    "(?:can|could|will|would|we'd|i'd|we'll|i'll|willing to|able to|happy to|prepared to|want to"
    "|like to|hoping to|hope to|looking to|going to|plan to|aim to) (?:[a-z]+ )?"
    "(?:spend|pay(?! off)|manage|(?:do|go|stretch|stretch to|go to|go up to|go as high as)"
    "(?= (?:about |around )?#))",
    "gwario, wario, fforddio, talu, dalu, cosg, chosg, caitheamh, chaitheamh, paigheadh",
    "phaigheadh, ioc",
)
# And these where the amount is the price: "want to buy a big house for £300,000"
_BUY = _words(
    "(?:buy|buying)(?! out), buyers?, purchase, purchasing, purchasers?, prynu, brynu, phrynu",
    "ceannach, cheannach",
)
_RENT = _words(
    "rent, renting, renters?, rental, rented, to let, tenants?, pcm, lodger, house ?share",
    "rhent, rhentu, rentu, mal, mhal, cios, chios, gcios",
)
_RENTING = re.compile(rf"{_RENT.pattern}|\b(?:rents|landlord|landlady)\b")
_A_MONTH = _words(
    r"a month, per month, each month, every month, monthly, pcm, p/m, pm, /month, /mo, /m",
    "per calendar month, y mis, sa mhios, gach mios, sa mhi, in aghaidh na miosa",
)
_NOT_A_MONTH = re.compile(
    r"# (?:[a-z]+ )?"
    + _any(
        r"a week, per week, weekly, pw, p/w, /week, a night, per night, a day, a year, per year",
        r"each year, yearly, annually, per annum, pa, p\.a, annual, an hour, per hour",
        "yr wythnos, y flwyddyn, san t-seachdain, sa bhliadhna, sa tseachtain, sa bhliain",
    )
)
# The most that somebody will pay: said right before the amount, or right after it
_LIMIT = re.compile(
    _any(
        "up to, upto, under, below, less than, cheaper than, no more than, not more than, at most",
        "at the most, max(?:imum)?(?: of)?, limit(?: of| is)?, no higher than, within",
        "hyd at, dan, llai na, dim mwy na, uchafswm(?: o)?, suas gu, nas lugha na, fo",
        "suas le, faoi, nios lu na, ar a mhead",
    )
    + r"[\s:]*(?:(?:about|around|the|a|is|be|price|rent|budget) +)*#"
    r"|#[\s-]*(?:(?:is|as|the|our|my|an?|absolute|per|month|pcm|rent) +)*"
    + _any(
        "max, maximum, tops, limit, or less, or under, or below, or lower, at most, ceiling",
        "at the (?:very )?most, ar y mwyaf, ar a mhead",
    )
)
# "At least £300,000", "more than": a limit only if turned round
_LOWER = re.compile(
    r"\b(?:at least|more than|over|above|beyond|higher than|from|minimum(?: of)?|upwards of"
    r"|o leiaf|mwy na|co-dhiu|barrachd air|ar a laghad|nios mo na)[\s:]*(?:about |around )?#"
)
_NO_MORE = re.compile(  # "can't go over £280k"
    r"(?:\b[a-z]+n't|\b(?:not|no|never|nothing|cannot|cant|dont|wont|refuse|without|dim|nid|chan|cha"
    r"|ni|nil)\b) ?(?:[a-z']+ ){0,5}?(?:more than|over|above|beyond|higher than|mwy na|barrachd air"
    r"|nios mo na) (?:about |around )?#"
)
_OR_MORE = re.compile(
    r"^\s?(?:\+(?!\s?[£\d])|or (?:more|above|over|higher)|and (?:up|over|above)|up\b|upwards"
    r"|plus\b(?!\s?[£\d])|minimum|at least|o leiaf|ar a laghad)"
)
_PAYING = _words("pay, spend, go, going, paying, spending, afford, stretch")
# "We can't afford £350,000", and not "no car, budget" or "can't drive": what they will not pay
_REFUSED = re.compile(
    r"(?:n't|\b(?:not|never|cannot|cant|dont|wont|nid|chan|ni|unable to)) (?:[a-z]+ ){0,3}?"
    + _any("afford, pay, spend, go, stretch, do, manage, buy, rent, have, fforddio, urrainn")
    + r"|(?:n't|\bnot|\bno longer) (?:about |around )?#"
    r"|\b(?:out of|outside|beyond|over|above) (?:our|my|the) (?:[a-z]+ )?budget"
)
# "It was £350,000", "not £350,000 but", and what takes the place of an earlier amount
_GONE = re.compile(
    r"\b(?:instead of|rather than|was|were|not|had) ?(?:about |around )?#"
    r"|\bused to (?:be|have|pay|rent|spend)\b|\b(?:old|previous|original|first) budget\b"
    r"|\b(?:had|spent|blew) (?:(?:an?|our|my|the|all) )*budget\b|\bbudget (?:spent|gone)\b"
)
_NOW = re.compile(r"\b(?:now|actually|instead)\b")
_CORRECTED = re.compile(
    r"\b(?:(?:make|call) (?:it|that)|sorry|oops|i mean(?:t)?|or rather|correction|wait|nope|no"
    r"|more like|(?:scrap|forget|ignore|strike|cancel|change|update) (?:it|that|this)(?: to)?"
    r"|on second thoughts?|(?:gone|went|now|raised|increased|cut|dropped|reduced) (?:up|down)?\s?to"
    r"|(?:now|actually)(?: (?:it's|its|it is|is))?|(?:it's|its|it is) (?:now|actually))"
    r"[\s,.:-]*(?:(?:more like|about|around|say|to) )?$"
)
# "Could be £320k at a push" is what they would rather not pay
_AT_A_PUSH = re.compile(
    r"\bat a (?:push|stretch|pinch)\b|\bif (?:we|i|it) (?:have|had|has|really|must|need)\b"
    r"|\bif need be\b|\b(?:maybe|perhaps|possibly|might|could)\b|\bstretch\b|\bfor the right\b"
)

# --- What else an amount is said of -----------------------------------------------------

# Of any size. What somebody has, earns or owes, and what is run or built
_MONEY = (
    "salary, salaries, wages?, earn(?:s|ing|ings|ed)?, incomes?, bonus, pension, deposit, savings?",
    "saved, inherit(?:ed|ance)?, equity, debts?, owes?, owed, won, settlement, payout, grants?",
    "redundancy, turnover, mortgages?, loans?, tax, stamp duty, insurance, life cover, allowance",
    "housing benefit, benefits?, universal credit, help",
    "cyflog, ennill, incwm, blaendal, cynilion, morgais",
    "tuarastal, cosnadh, tasgadh, morgaids, ioncam, earlais, coigilteas, morgaiste",
)
_LARGE = (
    *_MONEY,
    "extensions?, kitchen, bathroom, loft, conversion, renovat(?:e|ing|ions?), refurb(?:ishment)?",
    "repairs?, building works?, the works, roof, wedding, boat, business, shop, company, firm",
    "charity, clubs?, teams?, departments?, projects?, council, restaurant, cafe, bakery, salon",
    "marketing, advertising, research, training, care homes?, film, festival, equipment",
)
# And of less than a home costs
_SMALL = (
    "nursery, nurseries, childcare, child care, childminder, childminding, creche, fees?, heating",
    "energy, electricity, gas, water, bills?, commut(?:e|es|ing), cars?, vans?, motorbikes?",
    "travel, trains?(?! station), fares?, bus(?:es)?(?! (?:stop|station|route)s?), parking, petrol",
    "fuel, food, groceries, shopping, eating out, going out, gyms?, swimming, lessons?, holidays?",
    "service charge, ground rent, council tax, phone, broadband, furniture, clothes, tuition",
    "pets?, vets?, horses?, livery, hobbies, party, honeymoon, maintenance, care, garden(?! flat)",
)
# What may stand between a thing and its amount: "nursery fees are up to #", "# a month on the car"
_SAID_OF = (
    r"(?:'s\b|[\s:~'-]|\b(?:an?|the|our|my|is|are|be|was|of|at|for|up|to|under|below|less|more|no"
    r"|not|than|max|maximum|about|around|roughly|only|just|most|fees?|costs?|costing|bills?"
    r"|payments?|budgets?|limit|prices?|total|spend|spending|annual|yearly|monthly|now|currently"
    r"|pa|o|de|covers?|rent|contract|pass|ticket|classes)\b)*+"
)
_GOES_ON = (
    r"(?:[\s:-]|\b(?:an?|the|our|my|their|new|month|per|pcm|pm|max|maximum|budgets?|limit|or|less"
    r"|each|total|in|on|of|for|to|towards?|spend|spending|pay|paying|is|goes|set|aside|joint|off"
    r"|combined|annual|household|yearly|monthly|small|little|life|cover|building)\b)*"
)


def _of_these(*lists: str) -> re.Pattern[str]:
    things = _any(*lists)
    return re.compile(
        rf"(?P<before>{things})(?:{_SAID_OF}#|(?:(?:'s|s') (?:[a-z]+ )?| )budgets?\b[^#]*#)"
        rf"|#{_GOES_ON}{things}(?! (?:flat|house)s?\b)"
    )


_OF_A_LARGE, _OF_A_SMALL = _of_these(*_LARGE), _of_these(*_LARGE, *_SMALL)
# A station, a gym or a nursery that the home is to be near, or that they have none of
_NEAR = (
    r"\b(?:near|close to|next to|beside|not far from|within|by|with|ger|wrth|faisg|in aice|cois)\b"
)
_BY_THE_WAY = re.compile(
    rf"(?:{_NEAR}|\b(?:from|at|in|no|without|walk to|walking distance (?:to|of)))"
    r"(?: [a-z'-]+){0,3} ?$"
)
_ITS_OWN = re.compile(  # "childcare for two, up to £1,500 a month": the clause before
    rf"^(?:(?:our|my|the|an?|for|also) )*(?:(?!no )[a-z'-]+ )?{_any(*_LARGE, *_SMALL)}"
    r"(?: (?:costs?|fees?|bills?|for|to|is|are|on)\b.*)?$"
)
# What others pay
_OTHERS_PAY = re.compile(
    r"(?:(?<!\bwe )(?<!\bi )(?<!'d )(?<!can )(?<!could )(?<!would )(?<!will )(?<!to )(?<!'re )"
    r"\b(?:go|goes|going) for|\bwent for"
    r"|\b(?:fetch(?:es|ed)?|averag(?:e|es|ed|ing)|costs?|paid|pays|worth|valued at|been offered"
    r"|asking(?: price)?|advertised (?:at|for)|listed (?:at|for)|priced (?:at|from))\b"
    r"|\b(?:sell|sells|selling|sold|bought|got|saw|seen|lost|looked at|viewed|missed|found|offered"
    rf"|bid)\b(?:(?!{_BUDGET.pattern}|#|\blimit|\bmax).){{0,40}}\b(?:for|at|of)"
    r"|\b(?:market|sale|up) (?:for|at)|\b(?:start|starts|starting) (?:at|from)"
    r"|\b(?:dear|expensive|pricey)\b[^#]{0,20}\bat"
    r"|(?<!it's )(?<!it has )\b(?:gone|went) up(?: by)?"
    r"|\b(?:tenants?|lodgers?) (?:pay|pays|paying)\b[^#]{0,12}"
    r"|\b(?:prices|rents|houses|homes|flats|semis|terraces|bungalows|properties|places|apartments"
    r"|they|everything|most(?! (?:we|i)\b))\b[^#]{0,40}\b(?:is|are|were|seem|start|hit|reach))"
    r"(?: (?:is|are|of|at|for|about|around|roughly|nearly|almost|over|up|to|from|under|well|now"
    r"|only|just|say|a|an))* ?#"
    r"|# (?:[a-z]+ ){0,2}(?:are|were)\b"
    r"|# (?:is|was|seems|on) (?:[a-z]+ ){0,2}?(?:average|typical|norm|going rate)"
)
# "A house that costs up to £275,000"
_MAY_COST = re.compile(
    r"\b(?:(?:that|which|must|should|to|can|could) cost|that costs|costing)\b "
    rf"[^#]*(?:{_LIMIT.pattern})"
)
_OTHER_PEOPLE = re.compile(
    r"\b(?:my|our|his|her|their|the) (?:[a-z]+ )?(?:parents?|mum|mam|dad|mother|father|sisters?"
    r"|brothers?|friends?|neighbours?|boss|colleagues?|son|daughter|landlord|landlady|ex|cousin"
    r"|uncle|aunt|in-laws|grandparents)(?:(?:'s|') [^#]*#|(?: (?:has|have|had|can|could|wants?|will"
    r"|would|is|are|was|earns?|pays?|paid|spent|bought|buys?))(?= )[^#:]*#)"
    r"|\b(?:my|our) (?:partner|wife|husband) (?:has|have|earns?|gets?) [^#]*#"
    r"|(?:\b(?:nobody|no one|people|they|everyone|others)|^who) (?:can|could|will|would|want|ask)\b"
    r"|\b(?:clients|customers)\b[^#]*#"
    r"|(?<!family )(?<!household )(?<!couple )\bhas an? (?:[a-z]+ )?(?:budget\b[^#]*#|# budget)"
)
_AT_WORK = re.compile(
    r"(?<!can )(?<!could )(?<!to )\b(?:manag(?:e|es|ing)|handl(?:e|es|ing)|overse(?:e|es|eing)"
    r"|in charge of|responsible for|control(?:s|ling)?|holds?|holding|runs?|running|approve)\s"
    r"(?:(?!with\b|on\b)[a-z'-]+ ){0,3}(?:#|budgets?\b)"
    r"|\b(?:runs?|running|manag(?:e|es|ing)|leads?|leading|chair|coach|coaching|owns?"
    r"|head of|treasurer of)\s(?:[a-z'-]+ ){0,3}"
    r"(?:charity|clubs?|teams?|departments?|council|projects?|programme|ward"
    r"|company|business|firm|organisation|committee|society|festival|theatre|museum|school)\b"
    r"|\blook(?:s|ing)? after (?:an?|the|our) (?:[a-z]+ )?budget|\b(?:at|for) work\b|\bwork budget"
    r"|\bworks? on an? (?:[a-z]+ )?budget|\blive on an? (?:[a-z]+ )?budget|\bto live on\b"
    r"|# (?!(?:an?|the|our|my|is|in|as|for|of|or|max|maximum|total|overall|house|housing|home"
    r"|family|property|purchase|buying|moving|rent|rental|monthly|month|joint|shared|combined|tight|strict"
    r"|fixed|firm|absolute|rough|limited|modest|new|flat|pcm)\b)[a-z'-]+ budget\b"
)
# "Want to open a bakery, budget £200,000"
_A_VENTURE = re.compile(
    r"\b(?:open|start|launch|set up|expand)(?:ing)? (?:up )?(?:an?|our|my|the|another)\b"
)
# "£300,000 to spend on a robot": for none of who or what a home is for
_ON_WHAT = re.compile(
    r"(?:(?:#|month|pcm|max|maximum|budgets?|spend|total) for|\bspend(?:ing)? on) "
    r"(?:an?|the|our|my|his|her|another|some) (?P<what>(?:[a-z0-9'-]+ ?){1,4})"
    r"|(?:month|pcm|\bspend(?:ing)?) on (?P<which>(?:[a-z0-9'-]+ ?){1,4})"
)
# "Want to buy land for £120,000", "rent a desk", "office rent"
_BUY_WHAT = re.compile(
    r"\b(?:buy|buying|purchase|purchasing) (?!(?:in|near|by|with|for|up|at|around|about|within"
    r"|under|between|to|this|next|soon|together|our|my|first|outright|on|as|is|a|an|the)\b)[a-z]"
    r"|\b(?:buy|buying|purchase|purchasing) (?:an?|some|the|another) (?!(?:[a-z]+ ){0,3}$)[a-z]"
)
_PREMISES = re.compile(
    r"\b(?:office|desk|garage|storage|unit|stall|premises|allotment|field|land|pitch|stable)\b"
)
_FOR_A_HOME = _words(
    "us, me, famil(?:y|ies), couple, two, three, four, five, six, both, kids, child(?:ren)?, baby",
    "person, people, adults?, household, mother, mum, dad, parents?, daughter(?:'s)?, son(?:'s)?",
    "retirement, move, moving, first, one, starter, forever, dream, right, whole, lot, next",
    "moment, time, year, month, life, area, town, village, city, street, suburb, road, estate",
    "countryside, coast, outskirts, edge, line, route, schools?, gardens?, views?, space",
    "character, rent, own, income, salary, wages?, pension, benefits, bills, average, top, wreck",
    "doer-upper, fixer-upper, barn, farmhouse, lodge, caravan, houseboat, barge, plot",
)
_A_THING = re.compile(  # "near a £3m sports centre"
    r"\b(?:an?|the|this|that|new) # (?!(?:for|to|in|near|by|with|an?|per|max|maximum|or|on|at|as|of"
    r"|from|mark|range|total|absolute|ish)\b)(?P<what>(?:[a-z'-]+ ?){1,4})"
)
# "Want to buy a big house for £300,000", "houses up to £300,000", "£300,000 for a cottage"
_SEEK = r"\b(?:want|need|looking|look|searching|hunting|after|like|hoping|hope|trying|ready|plan)\b"
_THE_PRICE = re.compile(
    rf"(?:{_SEEK}[^#]*{_HOME.pattern}|{_BUY.pattern})[^#]*\b(?:for|at|around|about|under|below"
    r"|up to|within|with)(?: (?:about|around|up to|under|a|the))* #"
    rf"|(?<!with )(?<!have )(?<!own )(?<!build )(?<!let )(?<!sell ){_HOME.pattern}(?: in [a-z'-]+)?"
    r"(?: (?:for|at|of|that|costs?|costing|worth|priced|is|to be|must be))*[ :-]*"
    rf"(?:{_LIMIT.pattern})"
    r"|#(?: (?:or so|max|maximum|ish|total|or less))?(?: from (?:[a-z]+ ){1,4})? ?"
    rf"(?:to buy|for (?:(?:an?|our|my|the) )?(?:[a-z0-9-]+ ){{0,3}}{_HOME.pattern})"
)
# What is, and is no wish: "our house is £300,000", "we have a £300,000 house", "I rent for £900"
_A_FACT = re.compile(
    r"\b(?:our|my|ein|fy) (?:(?:old|current|own|present) )*(?:house|home|flat|place|property"
    r"|apartment|bungalow|cottage|terrace|ty)\b(?! (?:budget|hunt))"
    r"|\b(?:is|are|was|were|'s|mae|tha|ta)\s+"
    r"(?:(?:only|now|just|about|around|up|to|under|below|for|at) +)*#"
    r"|\b(?:have|got|own|with) an? #|\b(?:my|our) rent\b"
    r"|\brenting (?:[a-z]+ ){0,3}(?:at|for) #|\brent(?:ing)? now\b"
)
_PAID_NOW = re.compile(
    r"(?<!happy )(?<!mind )(?<!fine )(?<!ok )(?<!not )\bpaying (?:rent |of |about |around )*#|"
    r"(?<!can )(?<!could )(?<!only )(?<!will )(?<!would )\b(?:i|we|i'm|we're|am|are|currently)"
    r" (?:currently |now |already )?(?:pay|paying|rent|renting)\b(?!.*\bup to #)"
    r"|\brent(?:ing)? now\b|# (?:[a-z]+ ){0,4}(?:at the moment|currently|right now)\b"
)
# Counted or measured, with no £: "a town of 60,000", "40k from the sea", "10k runs"
_AWAY = re.compile(
    r"^\s?(?:from|away|off?|out|outside|strong|to (?:the|my|our|work)|on the clock"
    r"|by (?:car|train|bus|bike|road))\b"
)
_COUNTED = re.compile(
    r"^\s?(?:[a-z]+ )?(?:people|population|km|mi|feet|ft|sq|square|staff|run|race|[a-z]+s)\b"
)
_NOT_COUNTED = re.compile(
    r"^\s?(?:[a-z]+ )?(?:is|as|us|was|this|perhaps|beds|bedrooms|tops|pounds)\b"
)
_ITS_SIZE = re.compile(
    r"\b(?:towns?|villages?|city|cities|areas?|suburbs?|region|population)\b[^#]*#"
    r"|# (?:\w+ )?(?:town|city)\b"
)

# --- An amount with nothing beside it -----------------------------------------------------

# Where the home is to be. It can be told in any words, and says nothing of the amount
_A_PLACE = re.compile(  # in the text as it was written
    r"\b(?P<by>[Ii]n|[Nn]ear|[Aa]round|round|outside|to|from|towards|yn|yng|ger|ann an|ann am|i)\s+"
    r"(?:the )?[A-Z][\w'’-]+(?:[ -](?:upon |on |of |the )?[A-Z][\w'’-]+)*"
)
_WHERE = re.compile(
    rf"(?P<said>#[^#]*?)(?:{_NEAR}|\bsomewhere\b).*"  # "£300,000 max near a park with ducks"
    rf"|{_NEAR}(?! an? #| #)[^#]*?(?=\b(?:for|at|of|around|about|between) #|{_LIMIT.pattern}|#)"
)
# What is paid with the rent: a home "£550 a month all in", and "rent plus council tax up to £900"
_ALL_IN = re.compile(r"\ball in\b|\b(?:all )?bills incl|\bincl\w*\.? (?:all )?(?:the )?bills\b")
_WITH_THE_RENT = re.compile(
    r"\brent(?:(?:,| and| plus| with| \+| &|,? incl\w*\.?) (?:all |the |my |our )?"
    r"(?:bills|council tax|utilities|service charge|energy|water|heating)\b)+"
)
_BILLS = re.compile(r"\b(?:incl(?:uding|uded)?\.?|plus|before) (?:all )?bills\b|\bbills incl\w*")
_AS_ONE = re.compile(
    r"\bin the region of\b|\bin (?:total|all|cash|the bank|hand)\b|\bup north\b|\ball in\b"
    r"|\bor (?:so|thereabouts)\b|\bon my own\b"
)
_KNOWN = frozenset(
    "a an the it its s ll d re m ve t im ive we i us me our my is are be to for of at or so about"
    " around between from roughly approx approximately circa ca say have has got with would like"
    " can could will able willing happy prepared ready only just ish absolute total overall"
    " altogether together joint both ideally preferably probably hopefully please now actually"
    " instead maybe perhaps possibly might mark figure amount number pounds pound quid gbp sterling"
    " new first next one two three four five six time all looking look want wants wanting need"
    " needs seeking after hunting hoping hope build family starter forever period modern nice"
    " decent good cheap small bigger large own cash outright enough couple range upper price prices"
    " typical average month monthly per mo sea north south east west parking bathroom bathrooms"
    " either in near towards outside said stay staying keep each full think ideal sell up go wanna"
    " single mum mam dad parent parents kids child children man woman widow widower pensioner"
    " pensioners student students professional professionals retired"
    " mae gennym gen gennyf fi rydyn rydym rwy rwyf ein fy tua oddeutu rhwng hoffwn hoffem gallwn"
    " gallaf gallu eisiau chwilio o am ar yn ni n y yr"
    " airson air aig againn agam tha sinn mi bu leinn leam mu timcheall eadar urrainn dhuinn dhomh"
    " ur toil sireadh lorg sa le haghaidh ag ta linn liom ba mhaith thart idir".split()
)
# What an amount with nothing beside it may be, by the other words of its sentence
# "No mortgage", "near the motorway for work"
_BESIDE_THE_POINT = re.compile(
    r"\bno \w+|\b(?:for|to|from|near|by) (?:(?:my|our|the) )?(?:work|job)\b"
)
_OR_ELSE = _words(
    *_MONEY, "job, work, sold, sell, selling, sale, valued?, worth, i own, we own, owned, bought",
    "paid, costs?, went, neighbours?, next door, friends?, currently, raised, van",
    "own an?, gwerthu, werth, swydd, reic, luach, obair, diol, fiu, post",
)  # fmt: skip


def _plain(text: str) -> str:
    """In small letters, without accents and the names of places, one character for one."""
    text = _A_PLACE.sub(lambda m: m["by"].ljust(len(m[0])), text)
    out = []
    for c in text.replace("’", "'"):
        base = unicodedata.normalize("NFKD", c.lower())[:1]
        out.append(base if len(base) == 1 else " ")
    return _WITH_THE_RENT.sub(lambda m: "rent".ljust(len(m[0])), "".join(out))


class _Amount(NamedTuple):
    start: int  # of a range, where its lower end starts
    end: int
    value: float
    pounds: bool  # said to be, with a sign or a word
    ranged: bool
    short: bool  # "300k"
    low: int  # no word before this is about it, for another amount stands there
    high: int


def _amounts(text: str) -> Iterator[_Amount]:
    """Every amount of ``text`` that is in no other money. A range is one, its upper end."""
    found = list(islice(_AMOUNT.finditer(text), MOST_AMOUNTS))
    found = [m for m in found if m["sign"] or not _A_YEAR.search(text, 0, m.end())]
    for i, m in enumerate(found):
        before = found[i - 1] if i else None
        after = found[i + 1] if i + 1 < len(found) else None
        if after and _RANGE.fullmatch(text, m.end(), after.start()):
            continue
        ranged = before and _RANGE.fullmatch(text, before.end(), m.start())
        sign = m["sign"] or (before["sign"] if ranged else None)
        rest = text[m.end() : m.end() + 12]
        pounds = sign in ("£", "gbp") or m["times"] == "grand" or bool(_POUNDS.match(rest))
        if not pounds and (sign or _FOREIGN.match(rest)):
            continue
        dash = _DASH.search(text, m.end())
        ends = [m.start() for m in (after, dash) if m]
        yield _Amount(
            before.start() if ranged else m.start(), m.end(),
            float(re.sub("[, ]", "", m["number"])) * _TIMES.get(m["times"], 1),
            pounds, bool(ranged), m["times"] is not None,
            before.end() if before and not ranged else 0, min(ends, default=len(text)),
        )  # fmt: skip


class _Said(NamedTuple):
    """An amount, which is "#" here, with the words it stands among."""

    clause: str
    before: str  # the clause before it, if no other amount is there
    behind: str  # and the one after it
    sentence: str
    lead: str  # what comes right before it, whatever stops are there
    rest: str  # and right after


def _said(text: str, a: _Amount) -> _Said:
    def around(stops: re.Pattern[str], low: int, high: int) -> tuple[int, int]:
        starts = [m.end() for m in stops.finditer(text, low, a.start)]
        end = stops.search(text, a.end, high)
        return max(starts, default=low), end.start() if end else high

    def words(start: int, end: int) -> str:
        return " ".join(text[start:end].split())

    start, end = around(_CLAUSE, a.low, a.high)
    first, last = around(_SENTENCE, 0, len(text))
    stops = [a.low, *(m.end() for m in _CLAUSE.finditer(text, a.low, a.start))]
    earlier = [w for i, j in zip(stops, stops[1:], strict=False) if (w := words(i, j))]
    later = [w for w in _CLAUSE.split(text[end : a.high]) if w and w.strip()]
    rest = text[a.end : end]
    if pounds := _POUNDS.match(rest):
        rest = rest[pounds.end() :]
    clause = f"{words(start, a.start)} # {' '.join(rest.split())}".strip()
    return _Said(
        _NO_MORE.sub(lambda m: f"{'can spend ' * bool(_PAYING.search(m[0]))}up to #", clause),
        earlier[-1].rstrip(" ,.;:!?()&-") if earlier else "",
        " ".join(later[0].split()) if later else "",
        f"{words(first, a.start)} # {words(a.end, last)}",
        text[max(a.low, a.start - 40) : a.start],
        text[a.end : a.end + 24],
    )


def _bare(clause: str) -> bool:
    """Whether the clause has nothing in it but a home and its price, and where it is to be."""
    left = _WHERE.sub(lambda m: m["said"] or " ", _AS_ONE.sub(" ", _BILLS.sub(" ", clause)))
    for known in (_LIMIT, _SPEND, _BUY, _BUDGET, _RENT, _HOME, _A_MONTH):
        left = known.sub(" ", left)
    return _KNOWN.issuperset(re.findall(r"[a-z]+", left))


def _for_no_home(words: str) -> bool:
    """Whether ``words`` name what the money is for, and that is no home: "£300,000 to spend on a
    robot", "buying land", "rent a desk", "near a £3m sports centre"."""
    if re.search(r"\b(?:studio|workshop|room|space) for (?:my|our|his|her)\b", words):
        return True
    if _HOME.search(words):
        return False
    for named in (_ON_WHAT, _A_THING):
        for m in named.finditer(words):
            what = m["what"] or m.groupdict().get("which")
            if not any(w.search(what) for w in (_BUDGET, _RENT, _FOR_A_HOME, _LIMIT, _BUY)):
                return True
    return bool(_BUY_WHAT.search(words) or _PREMISES.search(words))


def _of_something_else(said: _Said, value: float) -> bool:
    """Whether the amount is said of anything but what they will pay for a home."""
    clause = _BILLS.sub(" ", said.clause)
    for m in (_OF_A_SMALL if value < SOME_HOME else _OF_A_LARGE).finditer(clause):
        if not m["before"] or not _BY_THE_WAY.search(clause[: m.start()]):
            return True
    if any(w.search(clause) for w in (_OTHER_PEOPLE, _AT_WORK)):
        return True
    if _OTHERS_PAY.search(clause) and not _MAY_COST.search(clause) and not _an_average(clause):
        return True
    ours = re.search(r"# (on|for) (?:our|my) (?:house|home|flat|place|semi|bungalow)\b", clause)
    if ours and (ours[1] == "on" or not (_BUDGET.search(clause) or _SPEND.search(clause))):
        return True  # spent on it, or what somebody offers for it
    return _for_no_home(clause) or bool(
        _A_VENTURE.search(said.sentence) and not _HOME.search(clause)
    )


def _an_average(clause: str) -> bool:
    """ "Somewhere the average house is under £300,000" is a wish."""
    return "averag" in clause and bool(_LIMIT.search(clause))


def _measure_of(said: _Said, a: _Amount) -> tuple[str, bool] | None:
    """The measure that an amount is a budget of, and whether the words say so by themselves."""
    clause, value = said.clause, a.value
    budget, spend, buy, rent, home, monthly, limited = (
        bool(w.search(clause)) for w in (_BUDGET, _SPEND, _BUY, _RENT, _HOME, _A_MONTH, _LIMIT)
    )
    bare = _bare(clause)
    beside = [w for w in (said.before, said.behind) if w and bare]
    if limited and not (budget or spend or rent or home):
        if _ITS_OWN.match(said.before) or _for_no_home(said.before):
            return None  # "childcare for two, up to £1,500 a month"
    beside = [w for w in beside if not _for_no_home(w) and not _ITS_OWN.match(w)]
    near = {
        w: any(w.search(side) for side in beside) for w in (_BUDGET, _SPEND, _BUY, _RENT, _HOME)
    }
    settled = budget or spend or near[_BUDGET] or near[_SPEND]
    whole = f"{said.before} {clause} {said.behind}"
    low, high = RANGES[PRIVATE_RENT]
    if low <= value <= high:
        year = not a.pounds and not monthly and 1900 <= value <= 2100
        if year or (re.search(r"\b(?:buy|buying|purchas\w+|mortgage)\b", whole) and not rent):
            return None
        if re.search(r"# (?:[a-z]+ ){0,2}(?:each|per person)\b", clause):
            return None
        of_rent = rent or near[_RENT] or (settled and _RENTING.search(said.sentence))
        if of_rent and (settled or limited or (bare and (monthly or a.pounds))):
            return PRIVATE_RENT, True
        all_in = a.pounds and _ALL_IN.search(f"{clause} {said.behind}")
        so_much = settled or (bare and (limited or home or near[_HOME] or all_in))
        return (PRIVATE_RENT, True) if monthly and so_much else None
    low, high = RANGES[HOUSE_PRICE]
    if not low <= value <= high or monthly or (rent and not (buy or budget or spend)):
        return None
    of_a_home = home or buy or near[_HOME] or near[_BUY]
    if value < SOME_HOME and not (of_a_home and (bare or budget)):
        return None
    if value >= A_PALACE and not of_a_home:
        return None
    sought = _THE_PRICE.search(clause) or (near[_BUY] and bare) or (bare and buy)
    if settled or sought:
        return HOUSE_PRICE, True
    if re.search(r"\bmy (?:partner|wife|husband) has\b", said.sentence):
        return None  # "I have £150k and my partner has £120k"
    # "Max £300,000, I work from home": behind a limit comes something else
    named = f"{said.before} {clause}" if limited else whole
    if not bare or _OR_ELSE.search(_BESIDE_THE_POINT.sub(" ", named)):
        return None
    if not a.pounds and not (a.short and value >= SURELY_A_HOME and (limited or a.ranged)):
        return None
    if value >= SURELY_A_HOME or (of_a_home and (limited or home)):
        return HOUSE_PRICE, limited or home
    return None


def budget_in(description: str) -> list[Condition]:
    """The limits that ``description`` sets on what a home costs: the highest amount named as one,
    or the one that corrects it. Who would buy or rent has two, and an area needs one of them
    (``conditions.with_the_budget``)."""
    text = _plain(description[:LONGEST])
    found: dict[tuple[str, bool], float] = {}
    last = None  # what the amount before was a budget of, though they have another now
    for a in _amounts(text):
        said = _said(text, a)
        clause, rest = said.clause, said.rest
        if _NOT_A_MONTH.search(clause) or _OR_MORE.match(rest) or _of_something_else(said, a.value):
            continue
        if not a.pounds and (
            _AWAY.match(rest)
            or _ITS_SIZE.search(clause)
            or (not a.short and _COUNTED.match(rest) and not _NOT_COUNTED.match(rest))
        ):
            continue
        if last and (_CORRECTED.search(said.lead) or _NOW.match(rest.strip())):
            if RANGES[last[0]][0] <= a.value <= RANGES[last[0]][1]:
                found[last] = a.value
                continue
        in_so_many_words = _BUDGET.search(clause) or _SPEND.search(clause) or _an_average(clause)
        if (_A_FACT.search(clause) or _PAID_NOW.search(clause)) and not in_so_many_words:
            continue
        if _LOWER.search(clause) and not a.ranged:  # not "from £280,000 to £320,000"
            continue
        what = _measure_of(said, a)
        last = what or last
        if not what or _GONE.search(clause) or _REFUSED.search(clause):
            continue
        hedged = _AT_A_PUSH.search(f"{said.lead} {clause[clause.index('#') :]}")
        if hedged and any(measure == what[0] for measure, _ in found):
            continue
        found[what] = a.value if _NOW.search(clause) else max(a.value, found.get(what, 0))
    if (HOUSE_PRICE, True) in found:
        found.pop((HOUSE_PRICE, False), None)
    return [
        Condition(measure=m, at_most=v)
        for m in RANGES for (measure, _), v in found.items() if m == measure
    ]  # fmt: skip


def limits_kept(given: object, known: Mapping[str, object]) -> list[dict] | None:
    """The budget of a profile as the page sends it: each of the two measures once, with one
    finite figure in its range. Anything else is left out. None where no limit was sent that can
    be read, which is not the empty list of somebody who took theirs off. ``known``: the pack's
    measures."""
    if not isinstance(given, list | tuple):
        return None
    kept: dict[str, dict] = {}
    for c in _listed(given):
        measure, value = c.get("measure"), c.get("at_most")
        if not isinstance(measure, str) or measure not in RANGES or measure in kept:
            continue
        if measure.partition(":")[2] not in known:
            continue
        if isinstance(value, bool) or not isinstance(value, int | float):
            continue
        low, high = RANGES[measure]
        if low <= value <= high:  # neither NaN nor a number past the end of the floats is
            kept[measure] = {"measure": measure, "at_most": value}
    return list(kept.values()) if kept or not given else None


def _listed(given: Sequence) -> Iterable[dict]:
    """The first few entries, as the page has them or as a tool made them."""
    for c in given[:10]:
        c = c.model_dump() if isinstance(c, Condition) else c
        if isinstance(c, dict):
            yield c
