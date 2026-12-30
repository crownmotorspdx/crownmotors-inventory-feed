#!/usr/bin/env python3
"""Build a *draft* OpenAI discovery JSONL file from Crown Motors PDX public listings.

No publishing is performed. This script must only run when the website permits automated
retrieval. Used automobile eligibility in OpenAI commerce is not yet confirmed.
"""
import argparse
import base64
import datetime as dt
import gzip
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

BASE = 'https://www.crownmotorspdx.com'
INDEX = BASE + '/used-vehicles/?_exclude=condition'
UA = 'CrownMotorsPDX-InventoryFeed/0.1 (dealer-owned audit; contact sales@crownmotorspdx.com)'
VIN_RE = re.compile(r'\b[A-HJ-NPR-Z0-9]{17}\b')
MONEY_RE = re.compile(r'(?:Sale\s*price\s*)?\$\s*([0-9]{2,3}(?:,[0-9]{3})+)', re.I)


def soup_from(html):
    return BeautifulSoup(html, 'html.parser')


def extract_links(html):
    soup = soup_from(html)
    out = {}
    for a in soup.find_all('a', href=True):
        url = urljoin(BASE, a['href']).split('#')[0]
        if urlparse(url).hostname not in {'www.crownmotorspdx.com', 'crownmotorspdx.com'}:
            continue
        if '/vehicle/used-' not in urlparse(url).path.lower():
            continue
        title = a.get_text(' ', strip=True)
        if not title or len(title) < 14:
            continue
        out[url] = title
    # DealerTower sometimes renders a complete inventory card without a usable
    # vehicle hyperlink. Recover this confirmed listing only while its stock
    # number AND exact title appear on the current inventory index page.
    # Do not infer stock from an old detail page or previously published feed.
    recovery = (
        'E80788',
        '2020 Ford F350 Super Duty Crew Platinum 22" Hostile 37" MT',
        BASE + '/vehicle/used-2020-Ford-F350SuperDutyCrew-Platinum22Hostile37MT-Gladstone-OR-1FT8W3BT8LEE80788/',
    )
    stock, expected_title, vehicle_url = recovery
    visible_text = soup.get_text(' ', strip=True)
    if re.search(r'\b' + re.escape(stock) + r'\b', visible_text) and expected_title in visible_text:
        out.setdefault(vehicle_url, expected_title)
    return out


def get_jsonld(soup):
    objs = []
    for tag in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(tag.string or tag.get_text())
        except (ValueError, TypeError):
            continue
        def walk(node):
            if isinstance(node, list):
                for x in node: walk(x)
            elif isinstance(node, dict):
                objs.append(node)
                for x in node.get('@graph', []): walk(x)
        walk(data)
    return objs


def text_after_label(soup, label):
    # DealerTower's rendered basic-information section uses label/value pairs.
    # Search tightly: do not fall back to marketing copy for mileage/price.
    pat = re.compile(r'^' + re.escape(label) + r'$', re.I)
    for s in soup.find_all(string=pat):
        node = s.parent
        if not node:
            continue
        for candidate in [node.find_next_sibling(), node.parent.find_next_sibling() if node.parent else None]:
            if candidate:
                v = candidate.get_text(' ', strip=True)
                if v and len(v) < 160: return v
    return None


def meta(soup, *names):
    for name in names:
        tag = soup.find('meta', attrs={'property': name}) or soup.find('meta', attrs={'name': name})
        if tag and tag.get('content'): return tag['content'].strip()
    return None


def dealercenter_photo(url):
    """Recognize genuine DealerCenter photos behind the site's image proxy.

    Website assets such as /_img/-... are *not* sufficient evidence that
    an image depicts the vehicle. The gallery proxy embeds its source URL
    in a base64url path segment, which we can check without fetching it.
    """
    parsed = urlparse(url)
    if parsed.scheme != 'https':
        return False
    if parsed.hostname == 'imagesdl.dealercenter.net':
        return parsed.path.lower().endswith(('.jpg', '.jpeg', '.png', '.webp'))
    if parsed.hostname not in ('crownmotorspdx.com', 'www.crownmotorspdx.com'):
        return False
    if not parsed.path.startswith('/_img/'):
        return False
    for part in parsed.path.strip('/').split('/'):
        if len(part) < 40 or not re.fullmatch(r'[A-Za-z0-9_-]+', part):
            continue
        try:
            raw = base64.urlsafe_b64decode(part + '=' * (-len(part) % 4)).decode('utf8')
        except (ValueError, UnicodeDecodeError):
            continue
        source = urlparse(raw)
        if source.scheme == 'https' and source.hostname == 'imagesdl.dealercenter.net' and source.path.lower().endswith(('.jpg','.jpeg','.png','.webp')):
            return True
    return False


def direct_image(soup, vin=None):
    """Choose a vehicle photograph; refuse ambiguous generic site graphics."""
    # Explicitly identify a video preview. Only the confirmed Reserve listing
    # needs a gallery override; other photos remain unchanged until reviewed.
    if vin == '1FT8W4DM1VEC05424':
        preview_urls = set()
        for img in soup.find_all('img'):
            if 'video preview' in img.get('alt', '').lower():
                value = img.get('src')
                if isinstance(value, str):
                    image = urljoin(BASE, value.strip())
                    if dealercenter_photo(image):
                        preview_urls.add(image)
        if preview_urls:
            for img in soup.find_all('img'):
                if not img.get('alt', '').strip().endswith(' - Image 3'):
                    continue
                if img.find_parent('a', href=True):
                    continue
                value = img.get('src')
                if isinstance(value, str):
                    image = urljoin(BASE, value.strip())
                    if dealercenter_photo(image) and image not in preview_urls:
                        return image
            return None
    candidates = []

    def add(value, priority):
        if isinstance(value, dict):
            value = value.get('url') or value.get('contentUrl')
        if not isinstance(value, str):
            return
        url = urljoin(BASE, value.strip())
        if dealercenter_photo(url):
            candidates.append((priority, url))

    # Vehicle-specific structured metadata has precedence.
    for obj in get_jsonld(soup):
        vals = obj.get('image')
        if isinstance(vals, list):
            for v in vals: add(v, 100)
        else:
            add(vals, 100)
    add(meta(soup, 'og:image', 'twitter:image'), 90)

    # Look through actual image/gallery tags, including lazy-loaded variants.
    for img in soup.find_all(['img', 'source']):
        for attr in ('data-full', 'data-full-src', 'data-zoom-image', 'data-large-image',
                     'data-original', 'data-src', 'data-lazy-src', 'src', 'poster'):
            add(img.get(attr), 80)
        for attr in ('srcset', 'data-srcset'):
            value = img.get(attr)
            if value:
                for option in value.split(','):
                    add(option.strip().split()[0], 80)

    # Some vehicle galleries store image URLs in data attributes.
    for tag in soup.find_all(True):
        for name, value in tag.attrs.items():
            if name.startswith('data-') and any(word in name for word in ('photo', 'image', 'thumb')):
                add(value, 60)

    # No generic fallback: missing images should fail validation rather than
    # silently publishing the same site asset for every inventory record.
    return max(candidates, key=lambda pair: pair[0])[1] if candidates else None


def valid_vin(value):
    """Require a plausible 17-character VIN, not a 17-letter model slug."""
    value = (value or '').upper()
    return bool(VIN_RE.fullmatch(value) and sum(c.isdigit() for c in value) >= 4)


# The site publishes the make on its VIN-specific Vehicle structured data.
# The title-only fallback is for older listing pages without that metadata.
# New makes do not require a code change when VIN and title corroborate the make.
TITLE_MAKES = (
    'Alfa Romeo', 'Aston Martin', 'Land Rover', 'Mercedes-Benz', 'Mercedes Benz',
    'Rolls-Royce', 'Rolls Royce', 'AM General', 'Acura', 'Audi', 'Bentley',
    'BMW', 'Buick', 'Cadillac', 'Chevrolet', 'Chrysler', 'Dodge', 'Ferrari',
    'Fiat', 'Ford', 'Genesis', 'GMC', 'Honda', 'Hummer', 'Hyundai', 'Infiniti',
    'Isuzu', 'Jaguar', 'Jeep', 'Kia', 'Lamborghini', 'Lexus', 'Lincoln',
    'Lotus', 'Lucid', 'Maserati', 'Mazda', 'McLaren', 'Mini', 'Mitsubishi',
    'Nissan', 'Polestar', 'Pontiac', 'Porsche', 'Ram', 'Rivian', 'Saab',
    'Saturn', 'Scion', 'Subaru', 'Suzuki', 'Tesla', 'Toyota', 'Volkswagen', 'Volvo',
)
TITLE_MAKE_RE = re.compile(
    r'^(?:19|20)\d{2}\s+(' + '|'.join(re.escape(x) for x in
                                     sorted(TITLE_MAKES, key=len, reverse=True)) + r')(?=\s|$)',
    re.I,
)


def make_name(value):
    if isinstance(value, dict):
        value = value.get('name')
    if not isinstance(value, str):
        return None
    value = ' '.join(value.split())
    # Reject URLs, decorative text, labels containing punctuation or other
    # malformed values rather than blindly exporting arbitrary JSON-LD strings.
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .&'-]{0,48}", value):
        return None
    return value


def make_key(value):
    return re.sub(r'[^a-z0-9]', '', value.lower())


def title_make_prefix(title, make):
    # Allow hyphen/space variants, but require a complete make immediately
    # after the model year, not a word anywhere in the description.
    name_pattern = r'[\s-]+'.join(re.escape(x) for x in re.split(r'[\s-]+', make))
    m = re.match(r'^(?:19|20)\d{2}\s+(' + name_pattern + r')(?=\s|$)', title, re.I)
    return m.group(1) if m else None


def identify_brand(soup, title, vin):
    if not valid_vin(vin):
        return None
    structured = []
    for obj in get_jsonld(soup):
        types = obj.get('@type', [])
        if isinstance(types, str):
            types = [types]
        if not isinstance(types, list) or not any(
            t in ('Vehicle', 'Car', 'Truck', 'Motorcycle') for t in types
        ):
            continue
        obj_vin = str(obj.get('vehicleIdentificationNumber') or obj.get('vin') or '').upper()
        if obj_vin != vin:
            continue
        for field in ('manufacturer', 'brand', 'make'):
            if field in obj:
                make = make_name(obj[field])
                if not make:
                    return None
                structured.append(make)
    if structured:
        if len({make_key(x) for x in structured}) != 1:
            return None
        # A mismatch is a data-quality failure, not permission to guess.
        return title_make_prefix(title, structured[0])
    # Legacy fixture/pages without VIN-specific make information: use an
    # explicit recognized make, never guess the first word of a title.
    match = TITLE_MAKE_RE.match(title)
    return match.group(1) if match else None


def parse_detail(html, url, title_hint=''):
    soup = soup_from(html)
    body = soup.get_text('\n', strip=True)
    title = next((h.get_text(' ', strip=True) for h in soup.find_all('h1') if re.search(r'20\d\d', h.get_text(' ', strip=True))), None) or title_hint
    vin = None
    # Vehicle URLs end with the VIN, e.g. ...-1FT8W4DM1VEC05424/.
    # Never run a free-text VIN search on the entire model slug: the substring
    # F450SUPERDUTYCREW is 17 characters but is NOT a VIN.
    end_slug = urlparse(url).path.rstrip('/').split('-')[-1].upper()
    if valid_vin(end_slug):
        vin = end_slug
    if not vin:
        labeled = re.search(r'\bVIN\s*[:#]?\s*([A-HJ-NPR-Z0-9]{17})\b', body, re.I)
        if labeled and valid_vin(labeled.group(1)):
            vin = labeled.group(1).upper()
    if not vin:
        for obj in get_jsonld(soup):
            for key in ('vehicleIdentificationNumber', 'vin'):
                candidate = str(obj.get(key, '')).upper()
                if valid_vin(candidate):
                    vin = candidate
                    break
            if vin:
                break
    price = None
    for o in get_jsonld(soup):
        offers = o.get('offers')
        if isinstance(offers, dict) and offers.get('price'):
            try: price = int(float(str(offers['price']).replace(',','')))
            except ValueError: pass
            if price: break
    if not price:
        # Prefer price adjacent to the 'Sale price' label; not prices in related vehicles or narrative.
        m = re.search(r'Sale\s*price\s*\$\s*([0-9,]+)', body, re.I)
        if m: price = int(m.group(1).replace(',',''))
    desc_block = soup.find(lambda t: t.name in {'h2','h3'} and t.get_text(' ',strip=True).lower() == 'description')
    description = ''
    if desc_block:
        parts = []
        for sibling in desc_block.next_elements:
            if getattr(sibling, 'name', None) in {'h2','h3'} and sibling is not desc_block: break
            if getattr(sibling, 'name', None) in {'p','li'}:
                tx = sibling.get_text(' ', strip=True)
                if tx and tx not in parts: parts.append(tx)
        description = ' '.join(parts)[:5000]
    if not description:
        description = (meta(soup, 'description', 'og:description') or '')[:5000]
    # Use explicit mileage next to basic information rather than narrative.
    mileage = text_after_label(soup, 'Mileage')
    if not mileage:
        match = re.search(r'Basic information[\s\S]{0,600}?\bMileage\s*\n\s*([0-9,]+\s*miles)', body, re.I)
        if match: mileage = match.group(1)
    if mileage: description = (f'Odometer: {mileage}. ' + description)[:5000]
    brand = identify_brand(soup, title, vin)
    # We cannot infer in-stock status from 'Confirm availability'.
    record = {
        'item_id': vin, 'title': title[:150] if title else None,
        'description': description or None, 'url': url, 'brand': brand,
        'seller_name': 'Crown Motors PDX', 'image_url': direct_image(soup, vin=vin),
        'availability': 'unknown', 'price': f'{price:.2f} USD' if price else None,
        'target_countries': ['US'], 'store_country': 'US', 'condition': 'used',
        'is_eligible_checkout': False,
    }
    return record


def validate(rows, expected_min=1):
    required = ['item_id','title','description','url','brand','seller_name','image_url','availability','price','target_countries','store_country']
    errors = []
    seen = set()
    for i, row in enumerate(rows, 1):
        for field in required:
            if not row.get(field):
                context = f' ({row.get("item_id") or row.get("url") or "unknown VIN"})' if field == 'brand' else ''
                errors.append(f'Row {i}: missing {field}{context}')
        if row.get('item_id') and not valid_vin(row['item_id']): errors.append(f'Row {i}: invalid VIN {row["item_id"]}')
        if row.get('item_id') in seen: errors.append(f'Row {i}: duplicate VIN {row.get("item_id")}')
        seen.add(row.get('item_id'))
        if row.get('price') and not re.match(r'^\d+(?:\.\d{2}) USD$', row['price']): errors.append(f'Row {i}: invalid price')
        for key in ['url','image_url']:
            if row.get(key) and not row[key].startswith('https://'): errors.append(f'Row {i}: invalid {key}')
    images = [row.get('image_url') for row in rows if row.get('image_url')]
    if len(images) != len(set(images)):
        errors.append('Duplicate primary image URLs across vehicles; refusing potentially incorrect photos')
    if len(rows) < expected_min: errors.append(f'Count {len(rows)} below expected minimum {expected_min}')
    return errors


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', default='output/crown_inventory.jsonl.gz')
    ap.add_argument('--min-vehicles', type=int, default=5)
    ap.add_argument('--offline-fixture', help='Test with saved HTML for one detail page; no network')
    args = ap.parse_args()
    if args.offline_fixture:
        html = Path(args.offline_fixture).read_text(encoding='utf8')
        rows = [parse_detail(html, 'https://www.crownmotorspdx.com/vehicle/used-2027-Ford-F450-1FT8W4DM1VEC05424/')]
        errors = validate(rows, expected_min=1)
    else:
        sess = requests.Session(); sess.headers.update({'User-Agent':UA})
        # Honor robots.txt; fail closed if unreachable or disallowed.
        parser = RobotFileParser()
        try:
            robots_response = sess.get(BASE + '/robots.txt', timeout=20)
            robots_response.raise_for_status()
            parser.parse(robots_response.text.splitlines())
        except requests.RequestException as e:
            sys.exit(f'Cannot retrieve robots policy: {e}')
        if not parser.can_fetch(UA, INDEX):
            sys.exit('Automated inventory fetch not permitted')
        links = {}
        advertised_count = None
        for page in (1,2,3,4,5):
            target = INDEX if page==1 else INDEX+'&page='+str(page)
            if not parser.can_fetch(UA, target): sys.exit('robots policy disallows inventory page')
            response=sess.get(target,timeout=25);response.raise_for_status()
            if page == 1:
                match = re.search(r'\b(\d{1,4})\s+for\s+Sale\s+Vehicles?\s+Available\b', soup_from(response.text).get_text(' ', strip=True), re.I)
                if not match:
                    sys.exit('Cannot verify advertised website inventory count; refusing export')
                advertised_count = int(match.group(1))
                print(f'Website advertises {advertised_count} vehicles', flush=True)
            found = extract_links(response.text)
            print(f'Inventory page {page}: {len(found)} qualifying vehicle links, {sum(url not in links for url in found)} new', flush=True)
            if page>1 and (not found or all(url in links for url in found)): break
            links.update(found)
            time.sleep(1.5)
        if advertised_count is not None and len(links) != advertised_count:
            print(f'Website advertises {advertised_count} vehicles but found {len(links)} vehicle links', file=sys.stderr)
            sys.exit('Inventory discovery count mismatch; refusing incomplete export')
        if len(links)<args.min_vehicles:
            print('Discovered vehicle links (for comparison with the live website):', file=sys.stderr)
            for url, title in sorted(links.items()):
                print(f'  {url} | {title}', file=sys.stderr)
            sys.exit(f'Only found {len(links)} URLs; refusing incomplete export')
        rows=[]
        for url,title in links.items():
            if not parser.can_fetch(UA,url): sys.exit(f'robots policy disallows {url}')
            r=sess.get(url,timeout=25);r.raise_for_status()
            rows.append(parse_detail(r.text,url,title))
            time.sleep(1.5)
        errors=validate(rows, expected_min=args.min_vehicles)
    if errors:
        print('VALIDATION FAILED; previous feed will not be overwritten:',file=sys.stderr)
        for e in errors[:50]:print('  '+e,file=sys.stderr)
        sys.exit(2)
    path=Path(args.output);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.tmp')
    with gzip.open(tmp,'wt',encoding='utf8') as f:
        for row in rows:f.write(json.dumps(row,ensure_ascii=False)+'\n')
    tmp.replace(path)
    print(f'Created {len(rows)} rows: {path} (DRAFT only; automotive eligibility still unverified)')

if __name__=='__main__':main()
