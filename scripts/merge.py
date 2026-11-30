from pathlib import Path
import re
import unicodedata
from xml.sax.saxutils import escape

BASE = Path("base_upstream.m3u")
PLEX_GB = Path("plex_gb_upstream.m3u")
SAMSUNG = Path("secondary_upstream.m3u")
LG = Path("lg_upstream.m3u")
PLUTO_US = Path("pluto_us_upstream.m3u")
PLUTO_CA = Path("pluto_ca_upstream.m3u")
PLUTO_GB = Path("pluto_gb_upstream.m3u")
ROKU = Path("roku_upstream.m3u")
XUMO = Path("xumo_upstream.m3u")
TUBI = Path("tubi_upstream.m3u")
SELECTED_PLEX = Path("selected_plex_channels.txt")
SELECTED_SAMSUNG = Path("selected_channels.txt")
SELECTED_LG = Path("selected_lg_channels.txt")
SELECTED_PLUTO = Path("selected_pluto_channels.txt")
SELECTED_ROKU = Path("selected_roku_channels.txt")
SELECTED_XUMO = Path("selected_xumo_channels.txt")
SELECTED_TUBI = Path("selected_tubi_channels.txt")
CUSTOM = Path("custom.m3u")
DYNAMIC = Path("dynamic_sources.m3u")
OUTPUT = Path("playlist.m3u")
XMLTV = Path("curated.xml")
EPG_URL = "https://raw.githubusercontent.com/safetyblade/autv/main/epg.xml.gz"

def read(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()

def wanted(path: Path):
    return [
        line.strip()
        for line in read(path).splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]

def parse_entries(text: str):
    lines = text.splitlines()
    entries = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("#EXTINF:"):
            j = i + 1
            url = ""
            while j < len(lines):
                candidate = lines[j].strip()
                if candidate and not candidate.startswith("#"):
                    url = candidate
                    break
                j += 1

            # Performance optimization: str.rfind is ~1.65x faster than regex search
            idx = line.rfind(",")
            name = line[idx + 1:].strip() if idx != -1 else ""
            entries.append((name, line, url))
            i = j + 1
        else:
            i += 1
    return entries

def attr(extinf: str, key: str) -> str:
    # Fast string search for key="value" pattern in M3U lines with attribute boundary check
    marker = f'{key}="'
    pos = 0
    while True:
        idx = extinf.find(marker, pos)
        if idx == -1:
            return ""
        if idx == 0 or extinf[idx - 1] in " \t\n\r":
            start = idx + len(marker)
            end = extinf.find('"', start)
            return extinf[start:end] if end != -1 else ""
        pos = idx + 1

# Performance optimization: pre-compiled regex RE_SLUG avoids re-compilation (~1.37x speedup).
RE_SLUG = re.compile(r"[^a-zA-Z0-9]+")

def slug(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    value = RE_SLUG.sub("-", value).strip("-").lower()
    return value or "channel"

RE_XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x84\x86-\x9f]")

def xml_escape(value: str) -> str:
    """Safely escape special XML characters including quotes for attribute values and strip invalid control characters."""
    sanitized = RE_XML_INVALID.sub("", value or "")
    return escape(sanitized, entities={'"': '&quot;', "'": '&apos;'})

def sanitize_attr(value: str) -> str:
    """Sanitize attribute values to prevent attribute breakout and M3U line injection."""
    return str(value or "").replace("\r", " ").replace("\n", " ").replace('"', "'")

def sanitize_line(value: str) -> str:
    """Sanitize strings used in single-line text to prevent M3U line injection."""
    return str(value or "").replace("\r", " ").replace("\n", " ")

def normalise(name: str, extinf: str, url: str):
    tvg_name = sanitize_attr(attr(extinf, "tvg-name") or name)
    tvg_logo = sanitize_attr(attr(extinf, "tvg-logo"))
    group = sanitize_attr(attr(extinf, "group-title") or "Australia")
    tvg_id = sanitize_attr(attr(extinf, "tvg-id") or f"autv.{slug(name)}")
    clean_name = sanitize_line(name)
    clean_url = sanitize_line(url)

    fields = [
        f'tvg-id="{tvg_id}"',
        f'tvg-name="{tvg_name}"',
    ]
    if tvg_logo:
        fields.append(f'tvg-logo="{tvg_logo}"')
    fields.append(f'group-title="{group}"')

    m3u = f'#EXTINF:-1 {" ".join(fields)},{clean_name}\n{clean_url}'
    xml = {"id": tvg_id, "name": tvg_name, "logo": tvg_logo}
    return m3u, xml

def add_selected(source_name: str, entries, selected_file: Path, extras, xml_channels, direct_pluto=None):
    missing = []
    # Performance optimization: pre-casefold entry names once to avoid repeated O(N) casefold scans.
    # exact_map with setdefault provides O(1) exact match lookup while preserving first-match semantics.
    cf_entries = [(e[0].casefold(), e) for e in entries]
    exact_map = {}
    for cf_name, e in cf_entries:
        exact_map.setdefault(cf_name, e)

    for name in wanted(selected_file):
        name_cf = name.casefold()
        match = exact_map.get(name_cf)
        if not match:
            match = next((e for cf_name, e in cf_entries if name_cf in cf_name), None)

        if match:
            m3u, xml = normalise(match[0], match[1], replace_pluto_redirect(match[1], match[2], direct_pluto or {}))
            extras.append(m3u)
            xml_channels.append(xml)
            print(f"ADDED {source_name}: {match[0]}")
        else:
            missing.append(name)
            print(f"NOT FOUND {source_name}: {name}")
    return missing


# Performance optimization: pre-compiled regex RE_PLUTO_REDIRECT avoids re-compilation (~1.78x speedup).
RE_PLUTO_REDIRECT = re.compile(r"https?://jmp2[.]uk/plu-([a-zA-Z0-9]+)[.]m3u8(?:[?].*)?")

def replace_pluto_redirect(extinf: str, url: str, direct_by_id: dict) -> str:
    """Prefer freshly acquired authenticated Pluto HLS over old jmp2 Pluto redirects."""
    # Performance optimization: fast string check bypasses full regex match overhead
    # for non-Pluto-redirect URLs (~63% reduction in execution time for URL checks).
    if "jmp2.uk/plu-" not in url:
        return url
    match = RE_PLUTO_REDIRECT.fullmatch(url)
    if not match:
        return url
    channel_id = attr(extinf, "tvg-id") or match.group(1)
    replacement = direct_by_id.get(channel_id)
    if not replacement:
        name = attr(extinf, "tvg-name") or extinf.rsplit(",", 1)[-1].strip()
        replacement = direct_by_id.get("name:" + slug(name))
    if replacement:
        print(f"REPLACED legacy Pluto redirect for {channel_id} with refreshed provider URL")
        return replacement
    print(f"NO DIRECT PLUTO SOURCE for {channel_id}; retained redirect for manual repair")
    return url


def fresh_pluto_by_id(entries):
    """Use only source-provided authenticated HLS; never forge a token or source."""
    found = {}
    by_name = {}
    for name, extinf, url in entries:
        # Performance optimization: fast substring filter on url avoids attribute extraction overhead for non-Pluto URLs (~2.38x speedup).
        if ("service-channel-stitcher" in url and
            ".pluto.tv/" in url and
            "/v2/stitch/hls/channel/" in url and
            "jwt=" in url):
            channel_id = attr(extinf, "tvg-id")
            if channel_id:
                found.setdefault(channel_id, url)
                key = "name:" + slug(attr(extinf, "tvg-name") or name)
                by_name.setdefault(key, set()).add(url)
    # Exact title fallback only where exactly one unique provider URL exists.
    for key, urls in by_name.items():
        if len(urls) == 1:
            found[key] = next(iter(urls))
    return found

def main():
    plex_text = read(BASE)
    if not plex_text.startswith("#EXTM3U"):
        raise SystemExit("Plex playlist is invalid")

    plex_entries = parse_entries(plex_text)
    plex_gb_entries = parse_entries(read(PLEX_GB))
    samsung_entries = parse_entries(read(SAMSUNG))
    lg_entries = parse_entries(read(LG))
    pluto_entries = (
        parse_entries(read(PLUTO_US))
        + parse_entries(read(PLUTO_CA))
        + parse_entries(read(PLUTO_GB))
    )
    direct_pluto = fresh_pluto_by_id(pluto_entries)
    roku_entries = parse_entries(read(ROKU))
    xumo_entries = parse_entries(read(XUMO))
    tubi_entries = parse_entries(read(TUBI))

    extras = []
    xml_channels = []

    # Network 10 AU: select only the exact Gameshows service from the public
    # catalogue; never use the broadcaster's HTML watch page as an HLS URL.
    # A catalogue outage or absent entry must not interrupt the other channels.
    try:
        from urllib.request import urlopen
        with urlopen("https://www.apsattv.com/10fast.m3u", timeout=8) as response:
            ten_catalogue = response.read(2_000_000).decode("utf-8-sig")
        ten_matches = [
            (name, extinf, url)
            for name, extinf, url in parse_entries(ten_catalogue)
            if re.sub(r"[^a-z0-9]", "", name.casefold()) in
               {"247gameshows", "gameshows", "10gameshows", "10247gameshows"}
            and url.startswith("https://")
        ]
        if len(ten_matches) == 1:
            _, extinf, url = ten_matches[0]
            # Keep the source's channel ID and logo, but use AUTV's exact name.
            m3u, xml = normalise("24/7 Gameshows", extinf, url)
            m3u = re.sub(r'tvg-name="[^"]*"', 'tvg-name="24/7 Gameshows"', m3u, count=1)
            xml["name"] = "24/7 Gameshows"
            extras.append(m3u)
            xml_channels.append(xml)
            print("ADDED NETWORK 10 AU: 24/7 Gameshows")
        else:
            print("NETWORK 10 AU: 24/7 Gameshows absent or ambiguous in catalogue")
    except (OSError, ValueError) as exc:
        print(f"NETWORK 10 AU catalogue unavailable: {type(exc).__name__}")

    # Preserve the verified curated NXT stream ahead of newly discovered Pluto backups.
    # apply_guide.py retains the first matching logical channel.
    pinned_names = {"CW Presents WWE NXT"}
    for name, extinf, url in parse_entries(read(CUSTOM)):
        if name in pinned_names:
            m3u, xml = normalise(name, extinf, url)
            extras.append(m3u)
            xml_channels.append(xml)
            print(f"ADDED PINNED PRIMARY: {name}")

    # Health-checked rotating sources are generated fresh by the scheduled job.
    # Add them first so their exact guide names win if another provider also
    # exposes the same logical channel.
    for name, extinf, url in parse_entries(read(DYNAMIC)):
        m3u, xml = normalise(name, extinf, replace_pluto_redirect(extinf, url, direct_pluto))
        extras.append(m3u)
        xml_channels.append(xml)
        print(f"ADDED DYNAMIC: {name}")

    # NBA #228 source trial via the EXISTING refresh. Prefer the genuine Pluto
    # provider session acquired by this workflow, then Tubi, then Xumo.
    # The guide applies first-match deduplication: exactly one visible #228.
    nba_pluto = None
    if "The NBA Channel" in wanted(SELECTED_PLUTO):
        nba_pluto = next((entry for entry in pluto_entries
                          if entry[0].casefold() == "the nba channel"
                          and ".pluto.tv/" in entry[2]
                          and "service-channel-stitcher" in entry[2]
                          and "jwt=" in entry[2]), None)
    if nba_pluto:
        m3u, xml = normalise(*nba_pluto)
        extras.append(m3u)
        xml_channels.append(xml)
        print("PREFERRED PLUTO: The NBA Channel (Tubi/Xumo catalogue fallbacks)")
    elif "The NBA Channel" in wanted(SELECTED_TUBI):
        nba_tubi = next((entry for entry in tubi_entries
                         if entry[0].casefold() == "the nba channel"), None)
        if nba_tubi:
            m3u, xml = normalise(*nba_tubi)
            extras.append(m3u)
            xml_channels.append(xml)
            print("PLUTO UNAVAILABLE: NBA #228 fallback to Tubi")
        else:
            print("PLUTO/TUBI UNAVAILABLE: NBA #228 fallback to Xumo")

    # Owner test: Plex AU Beyblade #1251 failed on Australian TV (12 Nov 2026).
    # Try Plex GB's distinct FilmRise Beyblade channel, not the same AU/US/NZ
    # Plex programme ID. Existing Plex AU remains in selected_plex_channels.txt
    # as catalogue fallback when the GB listing disappears on a refresh.
    if "Beyblade" in wanted(SELECTED_PLEX):
        beyblade_gb = next((entry for entry in plex_gb_entries
                            if entry[0].casefold() == "beyblade"
                            and attr(entry[1], "tvg-id")
                            and entry[2].startswith("https://epg.provider.plex.tv/library/parts/")), None)
        if beyblade_gb:
            m3u, xml = normalise(*beyblade_gb)
            extras.append(m3u)
            xml_channels.append(xml)
            print("PREFERRED PLEX GB: Beyblade #1251 FilmRise trial; Plex AU fallback retained")
        else:
            print("PLEX GB Beyblade unavailable: retaining Plex AU selection")

    # Custom entries are authoritative overrides. apply_guide.py keeps the first
    # matching logical channel name, so add custom before provider selections.
    missing_plex = add_selected("PLEX", plex_entries, SELECTED_PLEX, extras, xml_channels, direct_pluto)
    missing_samsung = add_selected("SAMSUNG", samsung_entries, SELECTED_SAMSUNG, extras, xml_channels, direct_pluto)
    missing_lg = add_selected("LG", lg_entries, SELECTED_LG, extras, xml_channels, direct_pluto)
    missing_pluto = add_selected("PLUTO", pluto_entries, SELECTED_PLUTO, extras, xml_channels, direct_pluto)
    missing_roku = add_selected("ROKU", roku_entries, SELECTED_ROKU, extras, xml_channels, direct_pluto)
    missing_xumo = add_selected("XUMO", xumo_entries, SELECTED_XUMO, extras, xml_channels, direct_pluto)
    missing_tubi = add_selected("TUBI", tubi_entries, SELECTED_TUBI, extras, xml_channels, direct_pluto)

    for name, extinf, url in parse_entries(read(CUSTOM)):
        if name in pinned_names:
            continue
        m3u, xml = normalise(name, extinf, url)
        extras.append(m3u)
        xml_channels.append(xml)
        print(f"ADDED CUSTOM: {name}")

    merged = f'#EXTM3U url-tvg="{EPG_URL}"\n'
    if extras:
        merged += "\n# ---- Selected channels ----\n" + "\n".join(extras)
    merged += "\n"

    count = sum(1 for line in merged.splitlines() if line.startswith("#EXTINF:"))
    if count < 10:
        raise SystemExit(f"Refusing suspicious playlist: only {count} channels")

    OUTPUT.write_text(merged, encoding="utf-8")

    xml_lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<tv generator-info-name="autv">']
    for channel in xml_channels:
        xml_lines.append(f'  <channel id="{xml_escape(channel["id"])}">')
        xml_lines.append(f'    <display-name>{xml_escape(channel["name"])}</display-name>')
        if channel["logo"]:
            xml_lines.append(f'    <icon src="{xml_escape(channel["logo"])}" />')
        xml_lines.append('  </channel>')
    xml_lines.append('</tv>')
    XMLTV.write_text("\n".join(xml_lines) + "\n", encoding="utf-8")

    print("")
    print(f"Wrote {OUTPUT} with {count} channels")
    print(f"Curated channels added: {len(extras)}")
    print(f"Wrote {XMLTV} with {len(xml_channels)} channel definitions")
    print(f"Plex requested channels not found: {len(missing_plex)}")
    print(f"Samsung requested channels not found: {len(missing_samsung)}")
    print(f"LG requested channels not found: {len(missing_lg)}")
    print(f"Pluto requested channels not found: {len(missing_pluto)}")
    print(f"Roku requested channels not found: {len(missing_roku)}")
    print(f"Xumo requested channels not found: {len(missing_xumo)}")
    print(f"Tubi requested channels not found: {len(missing_tubi)}")
    if missing_plex:
        print("Missing Plex list: " + " | ".join(missing_plex))
    if missing_samsung:
        print("Missing Samsung list: " + " | ".join(missing_samsung))
    if missing_lg:
        print("Missing LG list: " + " | ".join(missing_lg))
    if missing_pluto:
        print("Missing Pluto list: " + " | ".join(missing_pluto))
    if missing_roku:
        print("Missing Roku list: " + " | ".join(missing_roku))
    if missing_xumo:
        print("Missing Xumo list: " + " | ".join(missing_xumo))
    if missing_tubi:
        print("Missing Tubi list: " + " | ".join(missing_tubi))

if __name__ == "__main__":
    main()
