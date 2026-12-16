"""Short, non-musical Foley fallback. All synthesis and WAV encoding stay in memory."""
from said._display_copy import messages as _said_display_copy
import re
import sys
import wave
from array import array
from io import BytesIO
from math import cos, exp, pi, sin
from random import Random

_RATE = 48000
CONTACT_FRAME = _RATE // 100
CONTACT_EFFECTS = frozenset({"table-hit", "door-knock", "footsteps"})
_CATALOG = {
    "auto": (_said_display_copy['game.foley.message_1'], (_said_display_copy['game.foley.message_5'], "Leises Stoffrascheln")),
    "table-hit": (_said_display_copy['game.foley.message_2'], (_said_display_copy['game.foley.message_6'], _said_display_copy['game.foley.message_7'])),
    "door-knock": (_said_display_copy['game.foley.message_3'], (_said_display_copy['game.foley.message_8'], _said_display_copy['game.foley.message_9'])),
    "footsteps": (_said_display_copy['game.foley.message_4'], (_said_display_copy['game.foley.message_10'], _said_display_copy['game.foley.message_11'])),
    "cloth": ("Stoff", ("Stoff raschelt", _said_display_copy['game.foley.message_12'])),
}


def effects() -> list[dict]:
    return [{"id": key, "name": name, "examples": list(examples)} for key, (name, examples) in _CATALOG.items()]


def _choose(text):
    def has(pattern):
        return re.search(r"\b(?:" + pattern + r")\b", text) is not None

    hits = {
        "table-hit": has(_said_display_copy['german.foley_bilingual_match_15'])
        and has(_said_display_copy['german.foley_bilingual_match_16']),
        "door-knock": has(_said_display_copy['german.foley_bilingual_match_17'])
        or (has(_said_display_copy['german.foley_bilingual_match_19']) and has(_said_display_copy['german.foley_bilingual_match_20'])),
        "footsteps": has(_said_display_copy['german.foley_bilingual_match_13']),
        "cloth": has(_said_display_copy['german.foley_bilingual_match_18'])
        or (has(_said_display_copy['german.foley_bilingual_match_21'])
            and has(_said_display_copy['german.foley_bilingual_match_22'])),
    }
    matches = [key for key, hit in hits.items() if hit]
    if len(matches) != 1 or has(_said_display_copy['german.foley_bilingual_match_14']):
        raise ValueError("Expected one unambiguous supported Foley description")
    return matches[0]


def _impact(buf, offset, rng, level, modes, contact):
    # A finite soft contact excites inharmonic panel modes and dies before their decay.
    width = round(_RATE * contact * rng.uniform(.87, 1.12))
    drive = [sin(pi * i / width)**2 for i in range(width)]
    norm = sum(drive)
    scale = rng.uniform(.95, 1.05)
    for hz, decay, gain in modes:
        angle = 2*pi*hz*scale/_RATE
        damping = exp(-1/(_RATE*decay))
        a, b = 2*damping*cos(angle), damping*damping
        impulse = level*gain*sin(angle)/norm
        y1 = y2 = 0.
        for i in range(min(len(buf)-offset, int(7*decay*_RATE))):
            value = a*y1 - b*y2 + (drive[i]*impulse if i < width else 0.)
            buf[offset+i] += value
            y2, y1 = y1, value


def _friction(buf, offset, rng, level, duration, low, high, attack):
    # Band-limited contact noise with a fluctuating friction envelope.
    fast = slow = 0.
    a, b = 1-exp(-2*pi*high/_RATE), 1-exp(-2*pi*low/_RATE)
    target = texture = 1.
    for i in range(min(len(buf)-offset, round(duration*_RATE))):
        if i % 240 == 0:
            target = rng.uniform(.35, 1.5)
        texture += .018*(target-texture)
        noise = rng.uniform(-1, 1)
        fast += a*(noise-fast)
        slow += b*(noise-slow)
        t = i/_RATE
        env = min(1., t/attack) * exp(-4*t/duration) * min(1., (duration-t)*500)
        buf[offset+i] += level*texture*env*(fast-slow)


def render(effect: str, prompt: str, seed: int) -> tuple[str, bytes]:
    if not isinstance(prompt, str) or type(seed) is not int or not isinstance(effect, str) or effect not in _CATALOG:
        raise ValueError("Invalid Foley parameters")
    text = prompt.casefold()
    key = _choose(text) if effect == "auto" else effect
    rng = Random(seed)
    buf = [0.] * round(_RATE * {"table-hit": .85, "door-knock": .68, "footsteps": 1.25, "cloth": .78}[key])
    start = CONTACT_FRAME
    if key == "table-hit":
        # Palm compression, knuckle contact, then a short rattle from the supports.
        _impact(buf, start, rng, 1., ((81,.085,1.), (153,.058,.8), (263,.041,.56),
                                      (441,.028,.33), (788,.016,.18)), .0036)
        _friction(buf, start, rng, .95, .09, 80, 1750, .0014)
        _friction(buf, start+97, rng, .18, .028, 750, 5100, .0005)
        _impact(buf, start+rng.randint(710, 1110), rng, .14, ((119,.048,1.), (374,.023,.8)), .002)
    elif key == "door-knock":
        _impact(buf, start, rng, 1., ((137,.072,.76), (243,.052,1.), (481,.035,.68),
                                      (793,.026,.64), (1253,.018,.48)), .00095)
        _friction(buf, start, rng, .85, .042, 320, 6100, .00045)
    elif key == "footsteps":
        for heel in (start, start+rng.randint(21800, 27800)):
            level = rng.uniform(.73, 1.)
            toe = heel + rng.randint(3100, 4900)
            _impact(buf, heel, rng, level, ((72,.044,1.), (169,.033,.7), (331,.025,.5)), .003)
            _friction(buf, heel, rng, .7*level, .11, 120, 3300, .002)
            _impact(buf, toe, rng, .5*level, ((101,.035,1.), (209,.025,.6)), .004)
            _friction(buf, toe, rng, .8*level, .22, 400, 4600, .015)
    else:
        for i in range(7):
            _friction(buf, start+i*3300+rng.randint(0, 1300), rng, rng.uniform(.3, 1.),
                      rng.uniform(.19, .34), rng.uniform(300, 900), rng.uniform(3500, 9000), .055)

    # Sparse early reflections. Use a separate dry signal to avoid a feedback comb.
    dry = buf.copy()
    for delay, gain in ((337, .1), (613, -.066), (1021, .042)):
        for i in range(delay, len(buf)):
            buf[i] += dry[i-delay]*gain
    # Remove subsonic drift from the one-sided contact force before peak scaling.
    pole = exp(-2*pi*25/_RATE)
    baseline = 0.
    for i, x in enumerate(buf):
        baseline += (1-pole)*(x-baseline)
        buf[i] = x-baseline
    db = {"table-hit": -4, "door-knock": -7, "footsteps": -10, "cloth": -14}[key]
    if re.search(r"\b(?:leise\w*|sanft\w*|soft\w*|quiet\w*)\b", text):
        db -= 7
    gain = 32767*10**(db/20)/max(map(abs, buf))
    pcm = array("h", (round(x*gain) for x in buf))
    if sys.byteorder != "little":
        pcm.byteswap()
    stream = BytesIO()
    with wave.open(stream, "wb") as wav:
        wav.setparams((1, 2, _RATE, 0, "NONE", "NONE"))
        wav.writeframes(pcm.tobytes())
    return key, stream.getvalue()
