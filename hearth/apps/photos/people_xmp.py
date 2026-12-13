"""The names of the people in a photo, written as XMP: the standard place photo
programs keep keywords and face tags. No Qt here.

Hearth writes each name four ways, so other programs find them:
  * dc:subject             keywords: Windows Explorer shows them as "Tags"
  * Iptc4xmpExt:PersonInImage   the news-photo standard for "who's in this photo"
  * MP:RegionInfo          Microsoft's People tags, with a box round each face
  * mwg-rs:Regions         the Metadata Working Group face boxes (digiKam and others
                           read these)
plus hearth:People, the names Hearth says are in the photo, and hearth:Keywords,
hearth:Persons and hearth:Faces, exactly what Hearth added to each list. Those are how
Hearth changes or takes out its own names later without touching keywords or face
tags that came from anywhere else.

Boxes are as Hearth found them: fractions of the photo the right way up.
"""
from __future__ import annotations

import hashlib
import io
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

Box = Tuple[float, float, float, float]     # left, top, width, height: fractions of the photo

X = "adobe:ns:meta/"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
DC = "http://purl.org/dc/elements/1.1/"
IPTC_EXT = "http://iptc.org/std/Iptc4xmpExt/2008-02-29/"
MP = "http://ns.microsoft.com/photo/1.2/"
MPRI = "http://ns.microsoft.com/photo/1.2/t/RegionInfo#"
MPREG = "http://ns.microsoft.com/photo/1.2/t/Region#"
MWG_RS = "http://www.metadataworkinggroup.com/schemas/regions/"
ST_DIM = "http://ns.adobe.com/xap/1.0/sType/Dimensions#"
ST_AREA = "http://ns.adobe.com/xmp/sType/Area#"
HEARTH = "http://ns.hearth-photos.local/people/1.0/"

PREFIXES = {"x": X, "rdf": RDF, "dc": DC, "Iptc4xmpExt": IPTC_EXT, "MP": MP, "MPRI": MPRI,
            "MPReg": MPREG, "mwg-rs": MWG_RS, "stDim": ST_DIM, "stArea": ST_AREA,
            "hearth": HEARTH}

PACKET_START = '<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
PACKET_END = '\n<?xpacket end="w"?>'
PADDING = 2048     # spare room, so other programs can add a keyword without rewriting the file


class XmpError(ValueError):
    """The photo's existing XMP couldn't be read, so Hearth leaves it alone."""


@dataclass(frozen=True)
class PersonMark:
    """Someone in a photo: their name and the box round their face (None when they
    were added by hand, without a face)."""
    name: str
    box: Optional[Box] = None


def _q(namespace: str, name: str) -> str:
    return "{%s}%s" % (namespace, name)


for _prefix, _uri in PREFIXES.items():
    ET.register_namespace(_prefix, _uri)


# ================================================================ reading

def parse(xml_text: Optional[str]) -> ET.Element:
    """The XMP as an element tree with an rdf:RDF inside, or a new empty one."""
    if not xml_text or not xml_text.strip():
        return _empty_xmp()
    _keep_prefixes(xml_text)
    try:
        root = ET.fromstring(xml_text.strip().lstrip("﻿"))
    except ET.ParseError as e:
        raise XmpError(f"The photo's existing details couldn't be read ({e}).") from e
    if root.tag == _q(RDF, "RDF"):
        wrapper = ET.Element(_q(X, "xmpmeta"))
        wrapper.append(root)
        return wrapper
    if root.find(f".//{_q(RDF, 'RDF')}") is None:
        raise XmpError("The photo's existing details aren't in the usual XMP layout.")
    return root


def _empty_xmp() -> ET.Element:
    root = ET.Element(_q(X, "xmpmeta"))
    ET.SubElement(root, _q(RDF, "RDF"))
    return root


def _keep_prefixes(xml_text: str) -> None:
    """Keep the short names other programs gave their namespaces, so a rewritten
    file reads the same to a person looking inside it."""
    try:
        for _event, (prefix, uri) in ET.iterparse(io.StringIO(xml_text.strip().lstrip("﻿")),
                                                  events=("start-ns",)):
            if prefix and uri not in PREFIXES.values():
                try:
                    ET.register_namespace(prefix, uri)
                except ValueError:
                    pass                    # a reserved name like "ns0": ElementTree picks one
    except ET.ParseError:
        pass                                # parse() reports it


def _rdf(root: ET.Element) -> ET.Element:
    return root.find(f".//{_q(RDF, 'RDF')}") if root.tag != _q(RDF, "RDF") else root


def _descriptions(root: ET.Element) -> List[ET.Element]:
    return list(_rdf(root).findall(_q(RDF, "Description")))


def _list_items(prop: ET.Element) -> List[str]:
    return [(li.text or "").strip() for li in prop.iter(_q(RDF, "li")) if (li.text or "").strip()]


def list_property(root: ET.Element, namespace: str, name: str) -> List[str]:
    """The text items of a Bag/Seq property (e.g. dc:subject), wherever it is."""
    items: List[str] = []
    for desc in _descriptions(root):
        for prop in desc.findall(_q(namespace, name)):
            items += _list_items(prop)
    return items


def hearth_names(xml_text: Optional[str]) -> List[str]:
    """The names Hearth wrote into this XMP before (empty when none)."""
    if not xml_text:
        return []
    return list_property(parse(xml_text), HEARTH, "People")


def keywords(xml_text: Optional[str]) -> List[str]:
    """The keywords (dc:subject) in this XMP."""
    if not xml_text:
        return []
    return list_property(parse(xml_text), DC, "subject")


def has_keywords(root: ET.Element) -> bool:
    """True when the XMP already has a dc:subject (keyword) list."""
    return any(desc.find(_q(DC, "subject")) is not None for desc in _descriptions(root))


# ================================================================ changing

def merge_people(xml_text: Optional[str], marks: Sequence[PersonMark],
                 size: Optional[Tuple[int, int]] = None,
                 other_keywords: Sequence[str] = ()) -> Optional[str]:
    """The XMP with Hearth's names set to marks, keeping everything else.

    What Hearth added before is taken out first, so renaming someone or untagging them
    is put right. Keywords and face tags from other programs stay, and a name another
    program already wrote isn't added twice (nor taken out later). size is the photo's
    (width, height) the right way up, for the face boxes. other_keywords (e.g. from
    the older IPTC block) start a new keyword list so Windows still shows them.
    Returns None when nothing is left worth keeping.
    """
    root = parse(xml_text)
    added_before = {name: {n.lower() for n in _take_list(root, HEARTH, name)}
                    for name in ("Keywords", "Persons", "Faces")}
    _take_list(root, HEARTH, "People")
    their_keywords = _take_list(root, DC, "subject") if has_keywords(root) else list(other_keywords)
    their_keywords = [k for k in their_keywords if k.lower() not in added_before["Keywords"]]
    their_people = [n for n in _take_list(root, IPTC_EXT, "PersonInImage")
                    if n.lower() not in added_before["Persons"]]
    mp_kept = _take_regions(root, MP, "RegionInfo", added_before["Faces"])
    mwg_kept = _take_regions(root, MWG_RS, "Regions", added_before["Faces"])
    names = unique_names([m.name for m in marks])
    new_faces = _new_names(mp_kept + mwg_kept, marks)
    desc = ET.Element(_q(RDF, "Description"), {_q(RDF, "about"): ""})
    _add_bag(desc, DC, "subject", unique_names(their_keywords + names))
    _add_bag(desc, IPTC_EXT, "PersonInImage", unique_names(their_people + names))
    _add_mp_regions(desc, mp_kept, new_faces)
    _add_mwg_regions(desc, mwg_kept, new_faces, size)
    _add_bag(desc, HEARTH, "People", names)
    _add_bag(desc, HEARTH, "Keywords", _not_in(names, their_keywords))
    _add_bag(desc, HEARTH, "Persons", _not_in(names, their_people))
    _add_bag(desc, HEARTH, "Faces", unique_names(m.name for m in new_faces))
    if len(desc):
        _rdf(root).append(desc)
    _drop_empty_descriptions(root)
    if not len(_rdf(root)):
        return None
    return ET.tostring(root, encoding="unicode")


def _not_in(names: Sequence[str], already: Sequence[str]) -> List[str]:
    """The names Hearth adds to a list: those not in it already."""
    there = {n.lower() for n in already}
    return [n for n in names if n.lower() not in there]


def packet(xml_text: str) -> str:
    """XMP wrapped as a packet, with room to grow, ready to put in a file."""
    return PACKET_START + xml_text + "\n" + " " * PADDING + PACKET_END


def signature(marks: Iterable[PersonMark]) -> str:
    """A short fingerprint of what would be written, to tell when a photo needs
    writing again."""
    parts = sorted(f"{m.name}|{_box_text(m.box) if m.box else ''}" for m in marks)
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()[:16]


def unique_names(names: Iterable[str]) -> List[str]:
    """Names in order, without repeats (ignoring capitals)."""
    seen: Set[str] = set()
    out: List[str] = []
    for name in names:
        name = name.strip()
        if name and name.lower() not in seen:
            seen.add(name.lower())
            out.append(name)
    return out


def _take_list(root: ET.Element, namespace: str, name: str) -> List[str]:
    """Remove a list property everywhere, returning its items."""
    items: List[str] = []
    for desc in _descriptions(root):
        for prop in desc.findall(_q(namespace, name)):
            items += _list_items(prop)
            desc.remove(prop)
    return items


def _add_bag(desc: ET.Element, namespace: str, name: str, items: Sequence[str]) -> None:
    if not items:
        return
    bag = ET.SubElement(ET.SubElement(desc, _q(namespace, name)), _q(RDF, "Bag"))
    for item in items:
        ET.SubElement(bag, _q(RDF, "li")).text = item


def _drop_empty_descriptions(root: ET.Element) -> None:
    rdf = _rdf(root)
    for desc in list(rdf.findall(_q(RDF, "Description"))):
        has_values = any(key != _q(RDF, "about") for key in desc.attrib)
        if not len(desc) and not has_values:
            rdf.remove(desc)


# ================================================================ face regions

def _region_name(item: ET.Element) -> str:
    """The person's name in one region (Microsoft or MWG), however it's written."""
    for element in item.iter():
        for key, value in element.attrib.items():
            if key in (_q(MPREG, "PersonDisplayName"), _q(MWG_RS, "Name")):
                return value.strip()
        if element.tag in (_q(MPREG, "PersonDisplayName"), _q(MWG_RS, "Name")):
            return (element.text or "").strip()
    return ""


def _take_regions(root: ET.Element, namespace: str, name: str, ours: Set[str]) -> List[ET.Element]:
    """Remove a region property everywhere, returning the regions that weren't
    Hearth's (other programs' face tags), to be written back."""
    kept: List[ET.Element] = []
    for desc in _descriptions(root):
        for prop in desc.findall(_q(namespace, name)):
            for bag in prop.iter(_q(RDF, "Bag")):
                kept += [li for li in bag.findall(_q(RDF, "li"))
                         if _region_name(li).lower() not in ours]
            desc.remove(prop)
    return kept


def _number(value: float) -> str:
    return f"{min(1.0, max(0.0, value)):.6f}".rstrip("0").rstrip(".") or "0"


def _clamped(box: Box) -> Box:
    left, top, width, height = (min(1.0, max(0.0, v)) for v in box)
    return left, top, min(width, 1.0 - left), min(height, 1.0 - top)


def _box_text(box: Box) -> str:
    return ", ".join(_number(v) for v in _clamped(box))


def _resource(parent: ET.Element, namespace: str, name: str) -> ET.Element:
    return ET.SubElement(parent, _q(namespace, name), {_q(RDF, "parseType"): "Resource"})


def _new_names(kept: List[ET.Element], marks: Sequence[PersonMark]) -> List[PersonMark]:
    """Hearth's marks, less anyone another program already tagged in this photo
    (and only the first mark for a name)."""
    theirs = {_region_name(li).lower() for li in kept}
    out: List[PersonMark] = []
    for mark in marks:
        if mark.name.lower() not in theirs:
            theirs.add(mark.name.lower())
            out.append(mark)
    return out


def _add_mp_regions(desc: ET.Element, kept: List[ET.Element], ours: Sequence[PersonMark]) -> None:
    if not kept and not ours:
        return
    info = _resource(desc, MP, "RegionInfo")
    bag = ET.SubElement(ET.SubElement(info, _q(MPRI, "Regions")), _q(RDF, "Bag"))
    bag.extend(kept)
    for mark in ours:
        li = ET.SubElement(bag, _q(RDF, "li"), {_q(RDF, "parseType"): "Resource"})
        if mark.box:                         # a name with no box is how Windows tags "in the photo"
            ET.SubElement(li, _q(MPREG, "Rectangle")).text = _box_text(mark.box)
        ET.SubElement(li, _q(MPREG, "PersonDisplayName")).text = mark.name


def _add_mwg_regions(desc: ET.Element, kept: List[ET.Element], marks: Sequence[PersonMark],
                     size: Optional[Tuple[int, int]]) -> None:
    ours = [m for m in marks if m.box] if size else []
    if not kept and not ours:
        return
    regions = _resource(desc, MWG_RS, "Regions")
    if size:
        ET.SubElement(regions, _q(MWG_RS, "AppliedToDimensions"),
                      {_q(ST_DIM, "w"): str(size[0]), _q(ST_DIM, "h"): str(size[1]),
                       _q(ST_DIM, "unit"): "pixel"})
    bag = ET.SubElement(ET.SubElement(regions, _q(MWG_RS, "RegionList")), _q(RDF, "Bag"))
    bag.extend(kept)
    for mark in ours:
        left, top, width, height = _clamped(mark.box)
        li = ET.SubElement(bag, _q(RDF, "li"), {_q(RDF, "parseType"): "Resource"})
        # MWG boxes are measured from their centre, not their top-left corner
        ET.SubElement(li, _q(MWG_RS, "Area"),
                      {_q(ST_AREA, "x"): _number(left + width / 2),
                       _q(ST_AREA, "y"): _number(top + height / 2),
                       _q(ST_AREA, "w"): _number(width), _q(ST_AREA, "h"): _number(height),
                       _q(ST_AREA, "unit"): "normalized"})
        ET.SubElement(li, _q(MWG_RS, "Name")).text = mark.name
        ET.SubElement(li, _q(MWG_RS, "Type")).text = "Face"


def regions_by_name(xml_text: Optional[str]) -> Dict[str, Optional[str]]:
    """name -> Microsoft rectangle text (or None) for every Microsoft People tag.
    Used to check a written file reads back as intended."""
    found: Dict[str, Optional[str]] = {}
    if not xml_text:
        return found
    root = parse(xml_text)
    for desc in _descriptions(root):
        for prop in desc.findall(_q(MP, "RegionInfo")):
            for li in prop.iter(_q(RDF, "li")):
                if _region_name(li):
                    rect = li.find(f".//{_q(MPREG, 'Rectangle')}")
                    found[_region_name(li)] = rect.text if rect is not None else None
    return found
