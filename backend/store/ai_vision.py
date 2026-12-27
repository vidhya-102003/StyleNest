import base64
import json
import math
import mimetypes
import re
import requests
from io import BytesIO
from PIL import Image

from django.conf import settings
from django.db.models import Avg
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from .models import Product

# Fashion-aware RGB palette for local color similarity fallback
COLOR_NAMES = [
    ('Blush', (232, 185, 182)),
    ('Dusty Rose', (198, 134, 140)),
    ('Deep Wine', (92, 26, 43)),
    ('Burgundy', (128, 30, 52)),
    ('Crimson Red', (178, 34, 52)),
    ('Coral', (224, 122, 102)),
    ('Ivory', (245, 240, 232)),
    ('Cream', (232, 220, 200)),
    ('Pearl White', (248, 248, 248)),
    ('Champagne', (218, 198, 165)),
    ('Warm Beige', (196, 170, 142)),
    ('Mocha Brown', (110, 72, 54)),
    ('Espresso', (60, 38, 32)),
    ('Soft Lavender', (190, 168, 205)),
    ('Sage Green', (145, 168, 142)),
    ('Emerald', (28, 105, 82)),
    ('Midnight Navy', (30, 42, 74)),
    ('Sky Blue', (135, 175, 210)),
    ('Charcoal', (58, 56, 60)),
    ('Jet Black', (22, 20, 22)),
    ('Gold', (198, 162, 82)),
    ('Silver', (185, 188, 194)),
]


def _rgb_dist(c1, c2):
    return math.sqrt((c1[0] - c2[0]) ** 2 + (c1[1] - c2[1]) ** 2 + (c1[2] - c2[2]) ** 2)


def _closest_color_name(rgb):
    best_name = 'Neutral'
    best_dist = 999999
    for name, ref in COLOR_NAMES:
        d = _rgb_dist(rgb, ref)
        if d < best_dist:
            best_dist = d
            best_name = name
    return best_name


def extract_dominant_rgb(image_source):
    """Extract center-weighted dominant RGB from a file path, bytes, or file-like object."""
    try:
        if isinstance(image_source, (bytes, bytearray)):
            img = Image.open(BytesIO(image_source))
        else:
            img = Image.open(image_source)
        img = img.convert('RGB')
        w, h = img.size
        # Focus on the center 60% where the garment/bag typically sits
        crop_box = (int(w * 0.2), int(h * 0.15), int(w * 0.8), int(h * 0.85))
        if crop_box[2] > crop_box[0] and crop_box[3] > crop_box[1]:
            img = img.crop(crop_box)
        img = img.resize((64, 64))
        pixels = list(img.getdata())
        # Filter out extreme pure-white studio background pixels when enough subject pixels exist
        subject = [p for p in pixels if not (p[0] > 242 and p[1] > 242 and p[2] > 242)]
        sample = subject if len(subject) > 100 else pixels
        avg_r = sum(p[0] for p in sample) // len(sample)
        avg_g = sum(p[1] for p in sample) // len(sample)
        avg_b = sum(p[2] for p in sample) // len(sample)
        return (avg_r, avg_g, avg_b)
    except Exception:
        return None


def _rgb_to_hex(rgb):
    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


def _gemini_generate_json(parts, system_prompt=None, max_tokens=500, temperature=0.4):
    api_key = getattr(settings, 'GEMINI_API_KEY', '').strip()
    if not api_key:
        return None
    model = getattr(settings, 'GEMINI_MODEL', 'gemini-2.5-flash')
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        'contents': [{'role': 'user', 'parts': parts}],
        'generationConfig': {
            'temperature': temperature,
            'maxOutputTokens': max_tokens,
            'responseMimeType': 'application/json',
        },
    }
    if system_prompt:
        payload['system_instruction'] = {'parts': [{'text': system_prompt}]}
    try:
        resp = requests.post(url, json=payload, timeout=18)
        if resp.status_code != 200:
            return None
        raw = resp.json()['candidates'][0]['content']['parts'][0]['text']
        return json.loads(raw)
    except Exception:
        return None


def describe_and_match_image(image_bytes, mime_type='image/jpeg', filename=''):
    """Analyze an uploaded outfit photo with Gemini Vision (or Pillow color fallback)
    and return closest matching catalog products.
    """
    dominant_rgb = extract_dominant_rgb(image_bytes) or (198, 134, 140)
    detected_color = _closest_color_name(dominant_rgb)
    detected_hex = _rgb_to_hex(dominant_rgb)

    products = list(
        Product.objects.select_related('category')
        .annotate(avg_rating=Avg('reviews__rating'))
    )
    in_stock = [p for p in products if p.total_stock > 0 and not p.is_upcoming_drop]
    by_id = {p.pk: p for p in in_stock}

    # Try Gemini Vision first if API key is configured
    catalog_summary = "\n".join(
        f"ID={p.pk} | {p.name} | Category={p.category.name} | Price=₹{int(p.effective_price)} | Desc={p.description[:80]}"
        for p in in_stock[:35]
    )
    b64 = base64.b64encode(image_bytes).decode('ascii')
    ai_json = _gemini_generate_json(
        parts=[
            {'inline_data': {'mime_type': mime_type or 'image/jpeg', 'data': b64}},
            {'text': (
                "Analyze this fashion/accessory photo and pick the closest matching StyleNest items.\n"
                f"CATALOG:\n{catalog_summary}\n\n"
                "Return JSON strictly:\n"
                '{"style_summary": "1 concise sentence describing garment, color, and vibe", '
                '"tags": ["3-5 short style keywords"], '
                '"matched_ids": [up to 8 integer IDs ranked best first]}'
            )},
        ],
        max_tokens=450,
    )
    if ai_json and isinstance(ai_json, dict) and ai_json.get('style_summary'):
        matched = []
        for idx, pid in enumerate(ai_json.get('matched_ids') or []):
            if str(pid).isdigit() and int(pid) in by_id:
                p = by_id[int(pid)]
                if p not in [m['product'] for m in matched]:
                    matched.append({
                        'product': p,
                        'match_pct': max(72, 98 - idx * 4),
                    })
        return {
            'mode': 'gemini',
            'summary': str(ai_json['style_summary']),
            'tags': [str(t) for t in (ai_json.get('tags') or [])[:5]],
            'dominant_color': detected_color,
            'dominant_hex': detected_hex,
            'matches': matched[:8],
        }

    # Smart local Pillow color + keyword similarity fallback
    fname_words = [
        w for w in re.sub(r'[^a-zA-Z0-9\s]', ' ', filename.lower()).split()
        if len(w) > 2 and w not in {'jpg', 'jpeg', 'png', 'webp', 'img', 'image', 'download', 'photo'}
    ]
    scored = []
    max_possible_rgb = 442.0  # sqrt(255^2 * 3)
    for p in in_stock:
        color_sim = 0.5
        if p.image:
            try:
                p_rgb = extract_dominant_rgb(p.image.path)
                if p_rgb:
                    color_sim = max(0.0, 1.0 - (_rgb_dist(dominant_rgb, p_rgb) / max_possible_rgb))
            except Exception:
                pass
        hay = f"{p.name} {p.description} {p.category.name}".lower()
        kw_hits = sum(1 for w in fname_words if w in hay)
        color_word_hit = 1 if detected_color.lower().split()[0] in hay else 0
        combined = (color_sim * 0.85) + min(0.15, kw_hits * 0.08 + color_word_hit * 0.07)
        match_pct = int(min(98, max(52, round(combined * 100))))
        scored.append((combined, match_pct, p))

    scored.sort(key=lambda row: row[0], reverse=True)
    matches = [{'product': p, 'match_pct': pct} for _, pct, p in scored[:8]]
    tags = [detected_color] + [w.title() for w in fname_words[:3]]
    return {
        'mode': 'local_vision',
        'summary': f"Detected a **{detected_color}** tone — here are the closest color and style matches from our in-stock collection.",
        'tags': tags[:5],
        'dominant_color': detected_color,
        'dominant_hex': detected_hex,
        'matches': matches,
    }


def generate_product_copy(image_bytes, mime_type='image/jpeg', category_name='Fashion', fallback_name='StyleNest Piece'):
    """Generate a chic editorial product title and description for Admin."""
    dominant_rgb = extract_dominant_rgb(image_bytes)
    color_name = _closest_color_name(dominant_rgb) if dominant_rgb else ''

    b64 = base64.b64encode(image_bytes).decode('ascii')
    ai_json = _gemini_generate_json(
        parts=[
            {'inline_data': {'mime_type': mime_type or 'image/jpeg', 'data': b64}},
            {'text': (
                f"You are a senior fashion copywriter for StyleNest (category: {category_name}). "
                "Write a chic, modern product name (3-6 words, no quotes, no price) and a concise editorial "
                "product description (2 sentences mentioning silhouette, color, and styling occasion). "
                'Respond strictly as JSON: {"name": "...", "description": "..."}'
            )},
        ],
        max_tokens=250,
        temperature=0.6,
    )
    if ai_json and isinstance(ai_json, dict) and ai_json.get('name') and ai_json.get('description'):
        return str(ai_json['name']).strip()[:200], str(ai_json['description']).strip(), 'gemini'

    # Smart local Pillow color-aware fallback copywriter
    cat_lower = (category_name or '').lower()
    if 'bag' in cat_lower:
        nouns = ('Structured Handbag', 'Sling Bag', 'Tote', 'Evening Clutch')
    elif 'accessor' in cat_lower or 'jewel' in cat_lower or 'necklace' in cat_lower:
        nouns = ('Statement Piece', 'Layered Accent', 'Editorial Charm', 'Finish')
    elif 'top' in cat_lower or 'blouse' in cat_lower:
        nouns = ('Chic Blouse', 'Draped Top', 'Tailored Top', 'Studio Top')
    else:
        nouns = ('Midi Dress', 'Atelier Dress', 'Silhouette Dress', 'Statement Dress')

    idx = sum(ord(ch) for ch in (fallback_name or 'x')) % len(nouns)
    noun = nouns[idx]
    title = f"{color_name} {noun}".strip() if color_name else f"Signature {noun}"
    desc = (
        f"Crafted in a flattering {color_name.lower() if color_name else 'timeless'} tone, "
        f"this {noun.lower()} brings effortless polish to every occasion. "
        f"Pair it with your favorite StyleNest accessories for a refined day-to-evening finish."
    )
    return title[:200], desc, 'local_vision'


def generate_product_copy_for_instance(product):
    if not product.image:
        return None
    try:
        with open(product.image.path, 'rb') as f:
            img_bytes = f.read()
        mime_type, _ = mimetypes.guess_type(product.image.path)
        return generate_product_copy(
            img_bytes,
            mime_type=mime_type or 'image/jpeg',
            category_name=product.category.name if product.category else 'Fashion',
            fallback_name=product.name,
        )
    except Exception:
        return None


@require_http_methods(["GET", "POST"])
def visual_search_view(request):
    context = {
        'searched': False,
        'error': '',
        'result': None,
    }
    if request.method == 'POST':
        uploaded = request.FILES.get('photo')
        if not uploaded:
            context['error'] = 'Please upload an outfit photo or screenshot to search.'
        elif uploaded.size > 8 * 1024 * 1024:
            context['error'] = 'Please upload an image smaller than 8 MB.'
        else:
            img_bytes = uploaded.read()
            result = describe_and_match_image(
                img_bytes,
                mime_type=uploaded.content_type or 'image/jpeg',
                filename=uploaded.name or '',
            )
            context['searched'] = True
            context['result'] = result
            context['preview_data_url'] = f"data:{uploaded.content_type or 'image/jpeg'};base64,{base64.b64encode(img_bytes).decode('ascii')}"
    return render(request, 'store/visual_search.html', context)
