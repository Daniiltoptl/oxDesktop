"""Generates the Material 3 Expressive README artwork for oxDesktop.

Usage: python tools/gen_readme_art.py docs/assets/readme
Writes hero-{light,dark}.svg, features-{en,ru}-{light,dark}.svg,
shapes-{light,dark}.svg. Text-free art stays language neutral.
"""
import math
import os
import sys
from xml.sax.saxutils import escape

OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)

# Brand palette of the client's "Aero Delta" theme
# (Telegram/Resources/aero-delta.tdesktop-theme, extera_app_icon.cpp):
#   #DA3018 windowBgActive / activeButtonBg / app icon
#   #9E1F0E msgOutBg / dialogsBgActive (the dusky brand red)
#   #FF5A43 windowActiveTextFg, #FF6C2A icon gradient
#   #141517 / #1B1C20 / #202227 / #25272E surfaces, #182533 + #6AB2F2 blue
# Dark art uses those values as is; light art is their tonal counterpart.
THEMES = {
    'light': dict(
        bg='#FFF8F6', surface='#FFFFFF', container='#FBEEEA',
        high='#F5E1DB', highest='#EFD5CE',
        primary='#DA3018', onPrimary='#FFFFFF',
        pc='#FFDAD2', onPc='#9E1F0E',
        sc='#F1E0DC', onSc='#4A2A24',
        tertiary='#2E70A5', tc='#D6E8F8', onTc='#182533',
        green='#E4E2E6', onGreen='#25272E',
        amber='#FFDCC6', onAmber='#7A2A00',
        text='#201A19', variant='#5B4440', outline='#E2C8C2',
        line='#EAD6D1', glass='#FFFFFF', glassOpacity='0.74',
    ),
    'dark': dict(
        bg='#141517', surface='#1B1C20', container='#1B1C20',
        high='#25272E', highest='#2C2E36',
        primary='#DA3018', onPrimary='#FFFFFF',
        pc='#9E1F0E', onPc='#FFDAD2',
        sc='#25272E', onSc='#DCDCDC',
        tertiary='#6AB2F2', tc='#182533', onTc='#9ECFF8',
        green='#4A2A24', onGreen='#FFB4A8',
        amber='#5E2309', onAmber='#FF9A6C',
        text='#F5F5F5', variant='#8E939D', outline='#2C2E36',
        line='#25272E', glass='#202227', glassOpacity='0.82',
    ),
}

FONT = ("'Google Sans Flex','Google Sans','Roboto Flex','Segoe UI Variable Display',"
        "'Segoe UI',Roboto,system-ui,sans-serif")


def polar_shape(cx, cy, r, lobes, amp, rot=0.0, samples=240):
    """Material 'cookie' / 'clover' / 'burst' shapes: r(t)=R(1+a cos(n t))."""
    pts = []
    for i in range(samples):
        t = 2 * math.pi * i / samples
        rr = r * (1 + amp * math.cos(lobes * (t + rot)))
        pts.append((cx + rr * math.cos(t), cy + rr * math.sin(t)))
    d = 'M' + ' L'.join(f'{x:.1f} {y:.1f}' for x, y in pts) + 'Z'
    return d


def rounded_triangle(cx, cy, r, corner):
    """Delta emblem: an equilateral triangle with rounded corners."""
    pts = [(cx + r * math.cos(a), cy + r * math.sin(a))
           for a in (-math.pi / 2, math.pi / 6, 5 * math.pi / 6)]
    d = ''
    for i in range(3):
        p0 = pts[i - 1]
        p1 = pts[i]
        p2 = pts[(i + 1) % 3]

        def toward(a, b, dist):
            dx, dy = b[0] - a[0], b[1] - a[1]
            ln = math.hypot(dx, dy)
            return (a[0] + dx / ln * dist, a[1] + dy / ln * dist)
        s = toward(p1, p0, corner)
        e = toward(p1, p2, corner)
        d += ('M' if i == 0 else 'L') + f'{s[0]:.1f} {s[1]:.1f} '
        d += f'Q{p1[0]:.1f} {p1[1]:.1f} {e[0]:.1f} {e[1]:.1f} '
    return d + 'Z'


def spin(cx, cy, dur, reverse=False):
    to = -360 if reverse else 360
    return (f'<animateTransform attributeName="transform" type="rotate" '
            f'from="0 {cx} {cy}" to="{to} {cx} {cy}" dur="{dur}s" '
            f'repeatCount="indefinite"/>')


def svg_open(w, h, title):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}" role="img" aria-label="{escape(title)}">'
            f'<title>{escape(title)}</title>')


def write(name, body):
    with open(os.path.join(OUT, name), 'w', encoding='utf-8', newline='\n') as f:
        f.write(body)


# ---------------------------------------------------------------- hero

def hero(t):
    W, H = 1280, 600
    s = [svg_open(W, H, 'oxDesktop: Telegram Desktop client with Material 3 Expressive design')]
    s.append('<defs>'
             f'<clipPath id="card"><rect width="{W}" height="{H}" rx="56"/></clipPath>'
             '<filter id="soft" x="-20%" y="-20%" width="140%" height="140%">'
             '<feGaussianBlur stdDeviation="18"/></filter>'
             '<filter id="lift" x="-10%" y="-10%" width="120%" height="130%">'
             '<feDropShadow dx="0" dy="10" stdDeviation="16" flood-color="#000" '
             f'flood-opacity="{0.10 if t is THEMES["light"] else 0.35}"/></filter>'
             '</defs>')
    s.append(f'<g clip-path="url(#card)">')
    s.append(f'<rect width="{W}" height="{H}" fill="{t["container"]}"/>')
    # Big expressive background shapes.
    s.append(f'<g><path d="{polar_shape(150, 90, 190, 9, 0.07)}" fill="{t["pc"]}" opacity="0.9"/>'
             f'{spin(150, 90, 90)}</g>')
    s.append(f'<g><path d="{polar_shape(1190, 560, 210, 4, 0.16)}" fill="{t["tc"]}" opacity="0.85"/>'
             f'{spin(1190, 560, 120, True)}</g>')
    s.append(f'<rect x="560" y="-60" width="120" height="260" rx="60" fill="{t["sc"]}" '
             f'transform="rotate(35 620 70)" opacity="0.8"/>')
    s.append(f'<circle cx="610" cy="560" r="70" fill="{t["green"]}" opacity="0.8"/>')

    # Emblem: Delta inside a 12-lobe cookie.
    ex, ey = 190, 250
    s.append(f'<g filter="url(#lift)"><g><path d="{polar_shape(ex, ey, 92, 12, 0.055)}" '
             f'fill="{t["primary"]}"/>{spin(ex, ey, 60)}</g>'
             f'<path d="{rounded_triangle(ex, ey + 8, 48, 14)}" fill="{t["onPrimary"]}"/></g>')
    # Wordmark.
    s.append(f'<text x="92" y="440" font-family="{FONT}" font-size="92" font-weight="800" '
             f'letter-spacing="-3" fill="{t["text"]}">ox<tspan fill="{t["primary"]}">Desktop</tspan></text>')
    # Platform chips.
    cx = 96
    for label, fill, fg in (('Windows', t['pc'], t['onPc']),
                            ('Linux', t['tc'], t['onTc']),
                            ('GPL-3.0', t['sc'], t['onSc'])):
        w = 26 + len(label) * 13.5
        s.append(f'<rect x="{cx}" y="478" width="{w:.0f}" height="48" rx="24" fill="{fill}"/>'
                 f'<text x="{cx + w / 2:.0f}" y="509" text-anchor="middle" font-family="{FONT}" '
                 f'font-size="21" font-weight="600" fill="{fg}">{label}</text>')
        cx += w + 12

    # Chat window mock.
    X, Y, WW, HH = 668, 64, 548, 472
    s.append(f'<g filter="url(#lift)"><rect x="{X}" y="{Y}" width="{WW}" height="{HH}" rx="36" fill="{t["bg"]}"/></g>')
    # Top bar.
    s.append(f'<circle cx="{X + 52}" cy="{Y + 50}" r="24" fill="{t["tc"]}"/>'
             f'<path d="{polar_shape(X + 52, Y + 50, 11, 4, 0.18)}" fill="{t["tertiary"]}"/>'
             f'<rect x="{X + 90}" y="{Y + 34}" width="150" height="14" rx="7" fill="{t["text"]}" opacity="0.85"/>'
             f'<rect x="{X + 90}" y="{Y + 56}" width="96" height="10" rx="5" fill="{t["primary"]}" opacity="0.75"/>'
             f'<rect x="{X + WW - 116}" y="{Y + 32}" width="84" height="36" rx="18" fill="{t["pc"]}"/>'
             f'<circle cx="{X + WW - 92}" cy="{Y + 50}" r="6" fill="{t["onPc"]}"/>'
             f'<circle cx="{X + WW - 74}" cy="{Y + 50}" r="6" fill="{t["onPc"]}" opacity="0.6"/>'
             f'<circle cx="{X + WW - 56}" cy="{Y + 50}" r="6" fill="{t["onPc"]}" opacity="0.35"/>')

    def bubble(x, y, w, h, out, lines, extra=''):
        fill = t['primary'] if out else t['high']
        fg = t['onPrimary'] if out else t['text']
        r = 26
        # Expressive bubbles: one tighter corner at the sender side.
        if out:
            d = (f'M{x + r} {y} H{x + w - r} Q{x + w} {y} {x + w} {y + r} '
                 f'V{y + h - 8} Q{x + w} {y + h} {x + w - 8} {y + h} H{x + r} '
                 f'Q{x} {y + h} {x} {y + h - r} V{y + r} Q{x} {y} {x + r} {y}Z')
        else:
            d = (f'M{x + r} {y} H{x + w - r} Q{x + w} {y} {x + w} {y + r} '
                 f'V{y + h - r} Q{x + w} {y + h} {x + w - r} {y + h} H{x + 8} '
                 f'Q{x} {y + h} {x} {y + h - 8} V{y + r} Q{x} {y} {x + r} {y}Z')
        s.append(f'<path d="{d}" fill="{fill}"/>')
        ly = y + 24
        for lw in lines:
            s.append(f'<rect x="{x + 20}" y="{ly}" width="{lw}" height="11" rx="5.5" fill="{fg}" opacity="0.8"/>')
            ly += 22
        s.append(extra)

    bubble(X + 28, Y + 104, 300, 78, False, [240, 170])
    # Sticker-ish expressive shape as an incoming media message.
    s.append(f'<g><path d="{polar_shape(X + 96, Y + 252, 56, 8, 0.09)}" fill="{t["amber"]}"/>'
             f'{spin(X + 96, Y + 252, 40)}</g>'
             f'<circle cx="{X + 80}" cy="{Y + 242}" r="7" fill="{t["onAmber"]}"/>'
             f'<circle cx="{X + 112}" cy="{Y + 242}" r="7" fill="{t["onAmber"]}"/>'
             f'<path d="M{X + 76} {Y + 266} Q{X + 96} {Y + 284} {X + 116} {Y + 266}" stroke="{t["onAmber"]}" '
             f'stroke-width="6" fill="none" stroke-linecap="round"/>')
    bubble(X + WW - 300, Y + 214, 272, 78, True, [210, 140])
    # Reactions chip under outgoing bubble.
    s.append(f'<rect x="{X + WW - 116}" y="{Y + 300}" width="88" height="34" rx="17" fill="{t["tc"]}"/>'
             f'<path d="{polar_shape(X + WW - 92, Y + 317, 9, 5, 0.25)}" fill="{t["tertiary"]}"/>'
             f'<rect x="{X + WW - 76}" y="{Y + 312}" width="34" height="10" rx="5" fill="{t["onTc"]}" opacity="0.8"/>')
    # Translucent composer pill with send FAB.
    cy = Y + HH - 74
    s.append(f'<rect x="{X + 24}" y="{cy}" width="{WW - 120}" height="56" rx="28" '
             f'fill="{t["glass"]}" fill-opacity="{t["glassOpacity"]}" stroke="{t["outline"]}" stroke-width="1.5"/>'
             f'<circle cx="{X + 56}" cy="{cy + 28}" r="13" fill="none" stroke="{t["variant"]}" stroke-width="3"/>'
             f'<rect x="{X + 86}" y="{cy + 22}" width="180" height="12" rx="6" fill="{t["variant"]}" opacity="0.45"/>')
    fx, fy = X + WW - 58, cy + 28
    s.append(f'<g><path d="{polar_shape(fx, fy, 32, 9, 0.07)}" fill="{t["primary"]}"/>{spin(fx, fy, 24)}</g>'
             f'<path d="M{fx - 11} {fy - 12} L{fx + 14} {fy} L{fx - 11} {fy + 12} L{fx - 6} {fy} Z" '
             f'fill="{t["onPrimary"]}" stroke="{t["onPrimary"]}" stroke-width="3" stroke-linejoin="round"/>')
    s.append('</g></svg>')
    return ''.join(s)


# ------------------------------------------------------------ features

ICON_SHAPES = [(9, 0.07), (4, 0.16), (12, 0.05), (6, 0.11), (5, 0.13), (8, 0.09)]


def glyph(kind, cx, cy, c):
    st = f'stroke="{c}" stroke-width="5" fill="none" stroke-linecap="round" stroke-linejoin="round"'
    if kind == 'palette':
        return (f'<path d="M{cx} {cy - 20} a20 20 0 1 0 0 40 c5 0 6-4 4-8 s0-8 6-8 h6 '
                f'a8 8 0 0 0 8-8 c0-9-11-16-24-16z" {st}/>'
                f'<circle cx="{cx - 9}" cy="{cy - 4}" r="3.5" fill="{c}"/>'
                f'<circle cx="{cx}" cy="{cy - 11}" r="3.5" fill="{c}"/>'
                f'<circle cx="{cx + 10}" cy="{cy - 6}" r="3.5" fill="{c}"/>')
    if kind == 'chat':
        return (f'<path d="M{cx - 20} {cy - 16} h40 a6 6 0 0 1 6 6 v20 a6 6 0 0 1 -6 6 h-24 '
                f'l-12 10 v-10 h-4 a6 6 0 0 1 -6 -6 v-20 a6 6 0 0 1 6 -6z" {st}/>'
                f'<path d="M{cx - 10} {cy - 3} h20 M{cx - 10} {cy + 7} h12" {st}/>')
    if kind == 'shield':
        return (f'<path d="M{cx} {cy - 22} l18 7 v12 c0 13 -8 21 -18 25 c-10 -4 -18 -12 -18 -25 v-12z" {st}/>'
                f'<path d="M{cx - 8} {cy + 1} l6 6 l11 -12" {st}/>')
    if kind == 'puzzle':
        return (f'<path d="M{cx - 18} {cy - 14} h10 a6 6 0 1 1 12 0 h10 v10 a6 6 0 1 1 0 12 '
                f'v10 h-10 a6 6 0 1 0 -12 0 h-10 v-10 a6 6 0 1 0 0 -12z" {st}/>')
    if kind == 'sparkle':
        return (f'<path d="M{cx - 4} {cy - 20} q2 14 16 16 q-14 2 -16 16 q-2 -14 -16 -16 q14 -2 16 -16z" '
                f'fill="{c}"/>'
                f'<path d="M{cx + 14} {cy - 22} q1 6 7 7 q-6 1 -7 7 q-1 -6 -7 -7 q6 -1 7 -7z" fill="{c}"/>')
    if kind == 'bolt':
        return f'<path d="M{cx + 4} {cy - 22} l-16 24 h12 l-4 20 l16 -24 h-12z" {st}/>'
    raise ValueError(kind)


FEATURES = {
    'en': [
        ('palette', 'Appearance', ['Material 3 Expressive styling,', 'accent colors and app icons,', 'avatar shapes, sticker sizes']),
        ('chat', 'Chats', ['Quote replies, saved deleted', 'messages, scheduled posts,', 'log in as a bot']),
        ('shield', 'Privacy', ['Ghost and streamer modes,', 'hidden phone number, peer IDs,', 'local online history']),
        ('puzzle', 'Plugins', ['Python plugins (.plugin, .elyx),', 'per-plugin settings,', 'icon packs, import and export']),
        ('sparkle', 'AI and OCR', ['Built-in AI chat with the', 'service you choose and text', 'recognition in images']),
        ('bolt', 'Network', ['oxWsProxy WebSocket proxy,', 'faster file transfers,', 'automatic updates']),
    ],
    'ru': [
        ('palette', 'Оформление', ['Стиль Material 3 Expressive,', 'акцентные цвета и иконки,', 'формы аватаров, стикеры']),
        ('chat', 'Чаты', ['Ответы с цитатой, удалённые', 'сообщения, отложенные посты,', 'вход под ботом']),
        ('shield', 'Приватность', ['Режимы призрака и стримера,', 'скрытие номера, ID чатов,', 'локальная история онлайна']),
        ('puzzle', 'Плагины', ['Плагины на Python (.plugin,', '.elyx) и их настройки,', 'иконки, импорт и экспорт']),
        ('sparkle', 'ИИ и OCR', ['Встроенный ИИ-чат с выбором', 'сервиса и распознавание', 'текста на картинках']),
        ('bolt', 'Сеть', ['WebSocket-прокси oxWsProxy,', 'ускоренная передача файлов,', 'автообновления']),
    ],
}


def features(t, lang):
    W, H = 1280, 640
    title = 'oxDesktop features' if lang == 'en' else 'Возможности oxDesktop'
    s = [svg_open(W, H, title)]
    containers = [(t['pc'], t['onPc']), (t['sc'], t['onSc']), (t['tc'], t['onTc']),
                  (t['green'], t['onGreen']), (t['amber'], t['onAmber']), (t['pc'], t['onPc'])]
    gap, cw, ch = 24, (W - 2 * 24) / 3, (H - 24) / 2
    for i, (kind, head, lines) in enumerate(FEATURES[lang]):
        col, row = i % 3, i // 3
        x, y = col * (cw + gap), row * (ch + gap)
        fill, fg = containers[i]
        # Alternate the card silhouette a little: expressive, not uniform.
        rx = 44 if (i % 2 == 0) else 28
        s.append(f'<rect x="{x:.0f}" y="{y:.0f}" width="{cw:.0f}" height="{ch:.0f}" rx="{rx}" fill="{t["container"]}"/>')
        lobes, amp = ICON_SHAPES[i]
        ix, iy = x + 76, y + 82
        s.append(f'<path d="{polar_shape(ix, iy, 46, lobes, amp, rot=i * 0.3)}" fill="{fill}"/>')
        s.append(glyph(kind, ix, iy, fg))
        s.append(f'<text x="{x + 36:.0f}" y="{y + 182:.0f}" font-family="{FONT}" font-size="34" '
                 f'font-weight="750" letter-spacing="-0.5" fill="{t["text"]}">{escape(head)}</text>')
        ly = y + 222
        for line in lines:
            s.append(f'<text x="{x + 36:.0f}" y="{ly:.0f}" font-family="{FONT}" font-size="21" '
                     f'fill="{t["variant"]}">{escape(line)}</text>')
            ly += 30
    s.append('</svg>')
    return ''.join(s)


# -------------------------------------------------------------- divider

def shapes(t):
    W, H = 1280, 96
    s = [svg_open(W, H, 'Material 3 Expressive shapes')]
    palette = [t['pc'], t['tc'], t['sc'], t['green'], t['amber'], t['primary']]
    kinds = [(9, 0.07), (4, 0.16), None, (12, 0.05), (6, 0.11), None, (5, 0.13), (8, 0.09)]
    x = 40
    i = 0
    while x < W - 40:
        k = kinds[i % len(kinds)]
        c = palette[i % len(palette)]
        if k is None:
            s.append(f'<rect x="{x - 40}" y="26" width="80" height="44" rx="22" fill="{c}"/>')
        else:
            s.append(f'<g><path d="{polar_shape(x, 48, 30, k[0], k[1])}" fill="{c}"/>'
                     f'{spin(x, 48, 30 + i * 4, i % 2 == 1)}</g>')
        x += 104
        i += 1
    s.append('</svg>')
    return ''.join(s)


for name, theme in THEMES.items():
    write(f'hero-{name}.svg', hero(theme))
    write(f'shapes-{name}.svg', shapes(theme))
    for lang in ('en', 'ru'):
        write(f'features-{lang}-{name}.svg', features(theme, lang))
print('ok')
