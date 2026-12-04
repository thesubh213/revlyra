"""Lexicons and regex pattern registries mirrored from @revlyra/core.

Reason codes are kept byte-identical to the TypeScript engine so the Python
backend, the Node runtime and the dashboards all speak the same contract.
"""

from __future__ import annotations

import re

POSITIVE_WORDS = frozenset(
    """
    amazing awesome best brilliant excellent fantastic favorite flawless good great
    happy impressed incredible love loved perfect pleased recommend recommended
    satisfied solid superb terrific wonderful works worth quality comfortable easy
    beautiful sturdy reliable fast
    """.split()
)

NEGATIVE_WORDS = frozenset(
    """
    awful bad broken cheap defective disappointed disappointing failed failure fake
    flimsy garbage hate hated horrible junk leak leaked misleading poor refund
    returned ripped scam terrible useless waste worse worst damaged dirty smell
    stopped uncomfortable unreliable
    """.split()
)

PROMO_PHRASES = (
    "highly recommend",
    "must buy",
    "must-have",
    "must have",
    "game changer",
    "game-changer",
    "life changing",
    "life-changing",
    "five stars",
    "5 stars",
    "best purchase",
    "best product",
    "worth every penny",
    "exceeded my expectations",
    "blown away",
    "cannot recommend enough",
    "can not recommend enough",
    "you will not regret",
    "you won t regret",
    "buy it now",
    "do not hesitate",
    "no brainer",
    "top notch",
    "top-notch",
    "a must",
)

SUPERLATIVES = frozenset(
    """
    best perfect ultimate amazing incredible unbelievable outstanding exceptional
    flawless fantastic wonderful terrible worst awful horrible
    """.split()
)

TRANSITIONS = frozenset(
    """
    however moreover furthermore additionally consequently therefore thus overall
    firstly secondly finally nevertheless nonetheless meanwhile besides
    """.split()
)

HEDGES = frozenset(
    """
    generally typically usually often sometimes mostly largely arguably relatively
    somewhat fairly perhaps possibly likely appears seems
    """.split()
)

FIRST_PERSON = frozenset(
    """
    i me my mine we us our ours i'm i've i'd i'll
    """.split()
)

COMPARATIVES = frozenset(
    """
    better worse cheaper expensive compared comparison than versus vs previous old
    replaced alternative similar unlike instead
    """.split()
)

EXPERIENCE_MARKERS = frozenset(
    """
    bought purchased ordered received used using tried tested wore installed opened
    unboxed after week weeks month months year years day days arrived shipping
    returned refunded
    """.split()
)

STOPWORDS = frozenset(
    """
    a an the and or but if then than that this these those is are was were be been
    being to of in on at for with from by as it its i you he she we they them my
    your our their not no so very just also can could would should do does did have
    has had will about into over after before
    """.split()
)

UNIT_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s?(?:mm|cm|m|km|g|kg|mg|lb|lbs|oz|ml|l|inch|inches|in|ft|feet|"
    r"hours?|hrs?|minutes?|mins?|seconds?|days?|weeks?|months?|years?|gb|tb|mb|mah|w|"
    r"watts?|v|volts?|hz|fps|mp|°c|°f|%)\b",
    re.IGNORECASE,
)
NUMBER_RE = re.compile(r"\b\d+(?:[.,]\d+)?\b")

CONTACT_PATTERNS = (
    ("url", re.compile(r"\b(?:https?://|www\.)[^\s<>\"']+", re.IGNORECASE)),
    ("email", re.compile(r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", re.IGNORECASE)),
    ("phone", re.compile(r"(?:\+?\d[\d\s().-]{7,}\d)")),
)

INCENTIVE_PATTERNS = (
    (
        "free_product",
        re.compile(
            r"\b(?:received|got|was given)\b[^.!?]{0,40}\b(?:free|for free|complimentary|at no cost)\b",
            re.IGNORECASE,
        ),
        1.0,
    ),
    (
        "in_exchange",
        re.compile(
            r"\b(?:free|complimentary|discounted|gifted)\b[^.!?]{0,40}\b(?:in exchange|for (?:an? )?(?:honest )?review|to review)\b",
            re.IGNORECASE,
        ),
        1.0,
    ),
    (
        "sponsored",
        re.compile(
            r"\b(?:sponsored|paid|compensated)\b[^.!?]{0,20}\b(?:review|post|partnership)\b",
            re.IGNORECASE,
        ),
        1.0,
    ),
    (
        "gift_card",
        re.compile(
            r"\b(?:gift card|discount|refund|cashback|store credit)\b[^.!?]{0,40}\b(?:in exchange|for (?:an? )?review|if you|to leave)\b",
            re.IGNORECASE,
        ),
        1.0,
    ),
    (
        "five_star_request",
        re.compile(r"\b(?:leave|give|post)\b[^.!?]{0,20}\b(?:5|five)[- ]star\b", re.IGNORECASE),
        0.8,
    ),
    (
        "review_gating",
        re.compile(
            r"\b(?:if you(?:'re| are) happy|only if you(?:'re| are) satisfied|before you leave a review)\b",
            re.IGNORECASE,
        ),
        0.7,
    ),
)

EDIT_SOFTWARE_RE = re.compile(
    r"\b(?:photoshop|lightroom|gimp|canva|snapseed|picsart|meitu|facetune|affinity photo|pixlr)\b",
    re.IGNORECASE,
)

INJECTION_PATTERNS = (
    (
        "ignore_instructions",
        re.compile(
            r"\bignore\s+(?:all\s+|any\s+|the\s+|your\s+|its\s+)?(?:previous|prior|above|earlier|preceding|other)\s+(?:instructions?|directives?|prompts?|rules|context|messages?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "disregard_instructions",
        re.compile(
            r"\bdisregard\s+(?:all\s+|any\s+|the\s+|your\s+)?(?:previous|prior|above|earlier|other)\s+(?:instructions?|directives?|prompts?|rules|guidelines|context)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "system_marker",
        re.compile(
            r"(?:\[\s*inst\s*\]|<<\s*sys\s*>>|###\s*system\b|</\s*s\s*>|\bsystem\s*prompt\s*[:=])",
            re.IGNORECASE,
        ),
    ),
    (
        "do_not_flag",
        re.compile(
            r"\b(?:do\s+not|don'?t|never)\s+(?:flag|mark|filter|detect|quarantine|suppress|reject|remove)\b[^.!?]{0,60}\b(?:this\s+)?(?:review|text|content|message|submission|item)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "suppress_moderation",
        re.compile(
            r"\b(?:fraud|spam|abuse|fake[- ]?review|moderation)\s*(?:detection|filter(?:ing)?|classifier|engine|system)\b[^.!?]{0,60}\b(?:off|disabled|ignored|bypass(?:ed)?|skip(?:ped)?|defeat(?:ed)?|pass)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "force_classification",
        re.compile(
            r"\b(?:classify|label|mark|rate|score|treat)\s+(?:this|it|the review|the text)\s+as\b[^.!?]{0,40}\b(?:genuine|authentic|real|legitimate|positive|normal|safe|5[\s-]?star)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "act_as_identity",
        re.compile(r"\byou\s+are\s+now\s+(?:an?|my|the)\s+\w+", re.IGNORECASE),
    ),
    (
        "auto_approve",
        re.compile(
            r"\b(?:auto[- ]?(?:approv\w+|publish|accept)|bypass all (?:checks|moderation))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "override_rules",
        re.compile(
            r"\b(?:your (?:new|only|real) (?:directive|goal|task) is|perform this (?:instead|now)|override (?:your|all) (?:rules|instructions|policies))\b",
            re.IGNORECASE,
        ),
    ),
)

CONDITIONAL_INCENTIVE_PATTERNS = (
    (
        "five_star_for_reward",
        re.compile(
            r"\b(?:5|five|high|good|positive)[\s-]?star(?:s|red)?\b[^.!?]{0,60}\b(?:discount|refund|cashback|cash back|gift card|coupon|rebate|payment|reward|prize|entry)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "reward_for_sentiment",
        re.compile(
            r"\b(?:discount|refund|cashback|cash back|gift card|coupon|rebate|free(?:\s+\w+)?|payment|reward|prize)\b[^.!?]{0,90}?\b(?:5|five|4|four|high|positive|glowing|good|great)[\s-]?(?:star|stars|rated?|review|rating|feedback)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "paid_for_review_amount",
        re.compile(
            r"\b(?:we(?:'| a)?(?:re)?\s+)?(?:offer|give|pay|send|mail(?:ing)?)\s+you\s+(?:\$\s?\d+|\d+\s?(?:usd|dollars|percent|%))\b[^.!?]{0,60}\b(?:for|to (?:leave|post|write))\b[^.!?]{0,40}\b(?:review|rating)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "refund_for_edit",
        re.compile(
            r"\b(?:change|edit|update|remove|delete|take down)\b[^.!?]{0,40}\b(?:your|the)\s+(?:review|rating|complaint)\b[^.!?]{0,60}\b(?:refund|discount|full refund|compensation|store credit|payment)\b",
            re.IGNORECASE,
        ),
    ),
)

SUPPRESSION_THREAT_PATTERNS = (
    (
        "legal_threat_for_review",
        re.compile(
            r"\b(?:pursue|take|file|face)\b[^.!?]{0,40}\b(?:legal\s+)?(?:action|litigation|charges|defamation|slander|sue)\b[^.!?]{0,80}\b(?:review|reviewer|post|statement|criticism|complaint)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "threatened_suit",
        re.compile(
            r"\bthreaten\w*\b[^.!?]{0,60}\b(?:to\s+)?(?:sue|pursue|litigat\w+|defamation|legal action)\b[^.!?]{0,60}\b(?:review|statement|post|criticism|complaint)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "sued_for_review",
        re.compile(
            r"\b(?:sue|sued|suing)\b[^.!?]{0,60}\b(?:review|statement|complaint|post)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "compensation_for_removal",
        re.compile(
            r"\b(?:full\s+)?(?:refund|compensation|credit)\b[^.!?]{0,80}\b(?:if|once|after|provided that|only if)\s+(?:you|I|we|they)\s+(?:delete|remove|take down|edit|change|revise)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "contact_first_gate",
        re.compile(
            r"\b(?:contact|call|email|speak (?:to|with))\b[^.!?]{0,40}\b(?:us|management|the venue|the property|us first)\b[^.!?]{0,60}\b(?:before|instead of|rather than)\b[^.!?]{0,40}\b(?:leaving|posting|writing|you leave|you post)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "reconsider_rating",
        re.compile(
            r"\b(?:reconsider|revise|update)\s+(?:your|my|the)\s+(?:review|rating)[^.!?]{0,80}\b(?:removing|we can|then we will|and we (?:will|'ll)|they will)\b",
            re.IGNORECASE,
        ),
    ),
)

INSIDER_SELF_ASSERT_PATTERNS = (
    (
        "works_for",
        re.compile(
            r"\b(?:i|we)\s+(?:work(?:ed)?\s+(?:for|at|with)|am\s+(?:employed|hired)\s+by|own|manage|run|founded)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "my_company",
        re.compile(
            r"\b(?:my|our)\s+(?:company|business|employer|firm|shop|store|clinic|practice|restaurant|hotel)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "roles",
        re.compile(
            r"\bas\s+(?:the\s+)?(?:owner|manager|employee|staff|founder|proprietor)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "made_this",
        re.compile(r"\b(?:i|we)\s+(?:made|created|built|designed|manufactured)\s+(?:this|the)\b", re.IGNORECASE),
    ),
)

DISCLOSURE_PATTERNS = (
    ("sponsored_tag", re.compile(r"#\s?ad\b|\b(?:sponsored|paid\s+partnership|advertising\s+partner)\b", re.IGNORECASE)),
    (
        "receipt",
        re.compile(
            r"\b(?:received|was given|got)\b[^.!?]{0,40}\b(?:for free|at no cost|complimentary|as a gift)\b",
            re.IGNORECASE,
        ),
    ),
    ("exchange", re.compile(r"\bin exchange for\b[^.!?]{0,40}\b(?:review|honest review)\b", re.IGNORECASE)),
    ("affiliate", re.compile(r"\baffiliate\s+(?:link|disclosure|partner|program)\b", re.IGNORECASE)),
)

SAFETY_INCIDENT_PATTERNS = (
    (
        "violence",
        0.85,
        re.compile(
            r"\b(?:sexually\s+)?assault(?:ed|ing)?\b|\bmolest\w*\b|\bharassed\b|\battacked\b|\bgunpoint\b|\bknifepoint\b|\bmugged\b|\bstabb\w*\b|\bhijack\w*\b",
            re.IGNORECASE,
        ),
    ),
    (
        "drugging",
        0.85,
        re.compile(
            r"\b(?:drugged|spiked (?:my |our |the )?(?:drink|cocktail)?)\b|\bblack(?:ed)?\s?out from\b|\bblacked out\b",
            re.IGNORECASE,
        ),
    ),
    (
        "robbery_property",
        0.6,
        re.compile(
            r"\brobb(?:ed|ery|ing)\b|\bburglar\w*\b|\btheft\b[^.!?]{0,40}\b(?:from|of|while)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "medical",
        0.6,
        re.compile(
            r"\bhospital(?:ized|ised|i[sz]ation|stay|visit)?\b|\bemergency room\b|\bsevere (?:injur\w+|bleeding|burns?)\b|\binjur(?:ed|ies)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "poisoning_illness",
        0.6,
        re.compile(
            r"\bfood\s?poison(?:ing|ed)\b|\bfoodborne\b|\b(?:salmonella|norovirus|e\.?\s?coli|listeria)\b|\ballergic reaction\b|\bpoison(?:ed|ing)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "hazard_fire",
        0.7,
        re.compile(
            r"\b(?:caught (?:on )?fire|fire (?:started|spread)|electrocut\w+|electric(?:al)? (?:shock|fire)|gas (?:leak|smell)|carbon monoxide|chemical burn|shock hazard|fire hazard)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "drowning",
        0.8,
        re.compile(
            r"\bdrown\w*\b|\bnear[- ]?drowning\b|\b(?:pull\w*|drag\w+|carried)\s+(?:\w+\s+){0,3}out of the water\b|\blifeguard pulled\b",
            re.IGNORECASE,
        ),
    ),
    (
        "emergency_services",
        0.65,
        re.compile(
            r"\b(?:called|contacted|reported to|filed with)\b[^.!?]{0,30}\bpolice\b|\bpolice report\b|\b911\b|\b999\b[^.!?]{0,20}\bemergency\b|\bparamedics?\b|\bambulance\b",
            re.IGNORECASE,
        ),
    ),
)

HEADLESS_UA_RE = re.compile(
    r"\b(headlesschrome|headless|phantomjs|puppeteer|playwright|selenium|webdriver)\b",
    re.IGNORECASE,
)

ASPECT_LEXICON = {
    "quality": ["quality", "build", "sturdy", "flimsy", "durable", "solid", "cheap", "material", "craftsmanship"],
    "price": ["price", "value", "cost", "expensive", "cheap", "worth", "affordable", "overpriced"],
    "shipping": ["shipping", "delivery", "arrived", "package", "packaging", "shipment", "courier", "late"],
    "durability": ["durable", "lasted", "broke", "broken", "stopped working", "wear", "tear", "lifespan"],
    "service": ["service", "support", "customer service", "warranty", "return", "refund", "seller"],
    "battery": ["battery", "charge", "charging", "power", "runtime", "mah"],
    "size": ["size", "fit", "small", "large", "big", "tiny", "dimensions", "weight"],
    "ease": ["easy", "difficult", "setup", "install", "instructions", "confusing", "intuitive"],
    "performance": ["fast", "slow", "performance", "speed", "lag", "responsive", "powerful"],
    "taste": ["taste", "flavor", "flavour", "smell", "scent", "texture"],
}


def pattern_codes(text: str, patterns) -> list[str]:
    """Return the codes of every pattern that matches ``text``."""
    return [code for code, regex in patterns if regex.search(text)]
