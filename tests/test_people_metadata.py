"""Saving the names of the people in a photo into the photo file: the names read back
in the standard places, the picture is never changed, other programs' details stay,
and the names can be changed or taken out again."""
from __future__ import annotations

import os

import pytest
from PIL import Image

from hearth.apps.photos import people_metadata as pm
from hearth.apps.photos import people_xmp as px
from hearth.apps.photos.people_xmp import PersonMark

OLD_TIME = 1_300_000_000        # 2011: the photo's modified date must survive

OTHER_PROGRAM_XMP = """<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF
 xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
 <rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:Rating="4"
  xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:MP="http://ns.microsoft.com/photo/1.2/"
  xmlns:MPRI="http://ns.microsoft.com/photo/1.2/t/RegionInfo#"
  xmlns:MPReg="http://ns.microsoft.com/photo/1.2/t/Region#">
  <dc:subject><rdf:Bag><rdf:li>Wedding</rdf:li></rdf:Bag></dc:subject>
  <MP:RegionInfo rdf:parseType="Resource"><MPRI:Regions><rdf:Bag>
   <rdf:li MPReg:Rectangle="0.5, 0.5, 0.1, 0.1" MPReg:PersonDisplayName="Auntie Val"/>
  </rdf:Bag></MPRI:Regions></MP:RegionInfo>
 </rdf:Description></rdf:RDF></x:xmpmeta>"""


def _jpeg(path, orientation: int = 1, xp_keywords: str = "", xmp: str = "") -> bytes:
    picture = Image.new("RGB", (400, 300), (180, 90, 40))
    exif = picture.getexif()
    exif[0x0110] = "Pocket Camera"
    if orientation != 1:
        exif[0x0112] = orientation
    if xp_keywords:
        exif[0x9C9E] = xp_keywords.encode("utf-16-le") + b"\0\0"
    extra = {"xmp": xmp.encode("utf-8")} if xmp else {}
    picture.save(path, "JPEG", exif=exif.tobytes(), quality=90, **extra)
    os.utime(path, (OLD_TIME, OLD_TIME))
    with open(path, "rb") as f:
        return f.read()


def _read(path) -> bytes:
    with open(path, "rb") as f:
        return f.read()


MUM = PersonMark("Mum", (0.1, 0.2, 0.3, 0.25))
GRANDAD = PersonMark("Grandad")                  # added by hand: no face box


# ---------------------------------------------------------------- into a JPEG

def test_names_go_into_a_jpeg_without_changing_the_picture(tmp_path):
    photo = tmp_path / "IMG_0001.jpg"
    before = _jpeg(photo)
    result = pm.save_names(str(photo), [MUM, GRANDAD])
    assert result.status == pm.WRITTEN
    after = _read(photo)
    assert pm.is_same_picture(before, after)                    # picture, EXIF: byte for byte
    assert Image.open(photo).getexif()[0x0110] == "Pocket Camera"
    assert os.stat(photo).st_mtime == OLD_TIME                  # still sorts where it did
    xmp = pm.jpeg_xmp(after)
    assert px.keywords(xmp) == ["Mum", "Grandad"]               # Windows shows these as Tags
    assert px.list_property(px.parse(xmp), px.IPTC_EXT, "PersonInImage") == ["Mum", "Grandad"]
    assert px.regions_by_name(xmp) == {"Mum": "0.1, 0.2, 0.3, 0.25", "Grandad": None}
    assert 'stArea:x="0.25"' in xmp and 'stArea:y="0.325"' in xmp     # MWG boxes: the centre
    assert [p.name for p in tmp_path.iterdir()] == ["IMG_0001.jpg"]   # no leftovers


def test_a_photo_stored_on_its_side_gets_the_size_it_is_shown_at(tmp_path):
    photo = tmp_path / "turned.jpg"
    _jpeg(photo, orientation=6)
    pm.save_names(str(photo), [MUM])
    xmp = pm.jpeg_xmp(_read(photo))
    assert 'stDim:w="300"' in xmp and 'stDim:h="400"' in xmp


def test_renaming_someone_puts_the_photo_right_and_keeps_other_keywords(tmp_path):
    photo = tmp_path / "IMG_0002.jpg"
    original = _jpeg(photo, xp_keywords="Holiday;Beach")
    pm.save_names(str(photo), [MUM, GRANDAD])
    pm.save_names(str(photo), [PersonMark("Mother", MUM.box)])
    xmp = pm.jpeg_xmp(_read(photo))
    assert px.keywords(xmp) == ["Holiday", "Beach", "Mother"]
    assert px.hearth_names(xmp) == ["Mother"]
    assert list(px.regions_by_name(xmp)) == ["Mother"]
    assert pm.is_same_picture(original, _read(photo))


def test_names_can_be_taken_out_again(tmp_path):
    photo = tmp_path / "IMG_0003.jpg"
    original = _jpeg(photo)
    pm.save_names(str(photo), [MUM, GRANDAD])
    assert pm.save_names(str(photo), []).status == pm.WRITTEN
    assert _read(photo) == original                             # exactly as it was
    assert pm.save_names(str(photo), []).status == pm.UNCHANGED


def test_other_programs_tags_and_details_are_kept(tmp_path):
    photo = tmp_path / "wedding.jpg"
    original = _jpeg(photo, xmp=OTHER_PROGRAM_XMP)
    pm.save_names(str(photo), [MUM, PersonMark("Auntie Val", (0.4, 0.4, 0.2, 0.2))])
    xmp = pm.jpeg_xmp(_read(photo))
    assert 'Rating="4"' in xmp
    assert px.keywords(xmp) == ["Wedding", "Mum", "Auntie Val"]
    # Auntie Val was already tagged by the other program: her box isn't doubled
    assert set(px.regions_by_name(xmp)) == {"Auntie Val", "Mum"}
    assert xmp.count("Auntie Val</MPReg") + xmp.count('PersonDisplayName="Auntie Val"') == 1
    pm.save_names(str(photo), [])
    xmp = pm.jpeg_xmp(_read(photo))
    assert px.keywords(xmp) == ["Wedding"] and 'Rating="4"' in xmp
    assert set(px.regions_by_name(xmp)) == {"Auntie Val"}
    assert pm.is_same_picture(original, _read(photo))


def test_a_photo_that_doesnt_check_out_is_left_exactly_as_it_was(tmp_path, monkeypatch):
    photo = tmp_path / "IMG_0004.jpg"
    original = _jpeg(photo)
    monkeypatch.setattr(pm, "is_same_picture", lambda old, new: False)
    result = pm.save_names(str(photo), [MUM])
    assert result.status == pm.SKIPPED and "left as it was" in result.message
    assert _read(photo) == original
    assert [p.name for p in tmp_path.iterdir()] == ["IMG_0004.jpg"]


def test_a_damaged_or_missing_photo_is_left_alone(tmp_path):
    photo = tmp_path / "cut_short.jpg"
    whole = _jpeg(photo)
    photo.write_bytes(whole[:300])
    result = pm.save_names(str(photo), [MUM])
    assert result.status == pm.SKIPPED and "damaged" in result.message
    assert _read(photo) == whole[:300]
    gone = pm.save_names(str(tmp_path / "unplugged.jpg"), [MUM])
    assert gone.status == pm.SKIPPED and "plugged in" in gone.message


def test_jpeg_blocks_are_copied_exactly():
    data = (b"\xff\xd8" + b"\xff\xe0\x00\x04ab" + b"\xff" + b"\xff\xdb\x00\x03c"
            + b"\xff\xda\x00\x02picture\xff\xd9")
    assert pm.with_xmp(data, None) == data
    with_names = pm.with_xmp(data, "<x/>")
    assert with_names.startswith(b"\xff\xd8\xff\xe0\x00\x04ab\xff\xe1")   # after the JFIF block
    assert pm.is_same_picture(data, with_names)
    assert pm.with_xmp(with_names, None) == data
    with pytest.raises(pm.NamesError):
        pm.with_xmp(data, "x" * 70_000)                        # more than a JPEG block holds


# ---------------------------------------------------------------- beside other files

def test_other_files_get_a_sidecar_that_goes_when_the_names_do(tmp_path, monkeypatch):
    photo = tmp_path / "IMG_0005.png"
    Image.new("RGB", (20, 10)).save(photo)
    original = _read(photo)
    assert pm.save_names(str(photo), [MUM]).status == pm.WRITTEN
    side = tmp_path / "IMG_0005.png.xmp"
    assert px.hearth_names(side.read_text("utf-8")) == ["Mum"]
    assert _read(photo) == original
    binned = []
    monkeypatch.setattr(pm.ops, "trash", lambda paths: (binned.extend(paths) or (list(paths), [], "")))
    pm.save_names(str(photo), [])
    assert binned == [str(side)]


def test_a_sidecar_from_another_program_keeps_its_details(tmp_path):
    photo = tmp_path / "IMG_0006.heic"
    photo.write_bytes(b"not really a heic")
    side = tmp_path / "IMG_0006.heic.xmp"
    side.write_text(OTHER_PROGRAM_XMP, "utf-8")
    pm.save_names(str(photo), [MUM])
    assert px.keywords(side.read_text("utf-8")) == ["Wedding", "Mum"]
    pm.save_names(str(photo), [])
    text = side.read_text("utf-8")
    assert px.keywords(text) == ["Wedding"] and 'Rating="4"' in text


# ---------------------------------------------------------------- a run over many photos

def test_only_photos_that_changed_are_written_again(tmp_path):
    photo = tmp_path / "IMG_0007.jpg"
    _jpeg(photo)
    job = pm.make_jobs({str(photo): [("Mum", MUM.box)]}, {})[0]
    first = pm.run_job(job)
    assert first.result.status == pm.WRITTEN and first.before[0] < first.result.size
    record = (job.signature, first.result.size, first.result.mtime)
    again = pm.make_jobs({str(photo): [("Mum", MUM.box)]}, {str(photo): record})[0]
    assert pm.is_up_to_date(again, first.result.size, first.result.mtime)
    assert pm.run_job(again).result.status == pm.UNCHANGED
    renamed = pm.make_jobs({str(photo): [("Mother", MUM.box)]}, {str(photo): record})[0]
    assert not pm.is_up_to_date(renamed, first.result.size, first.result.mtime)
    # a photo whose names all went is still visited, so they come out
    untagged = pm.make_jobs({}, {str(photo): record})
    assert [(j.path, j.marks, j.signature) for j in untagged] == [(str(photo), [], "")]


def test_the_summary_says_what_happened_in_plain_words():
    def outcome(status, message=""):
        return pm.JobOutcome(pm.NamesJob("p", []), pm.SaveResult("p", status, message), (0, 0.0))
    text = pm.describe_run([outcome(pm.WRITTEN), outcome(pm.WRITTEN), outcome(pm.UNCHANGED),
                            outcome(pm.SKIPPED, pm.NOT_FOUND)], is_taking_out=False,
                           is_stopped=False)
    assert text.splitlines() == [
        "Saved names into 2 photos.", "1 photo already up to date.", "1 photo left as they were:",
        f"  • 1 – {pm.NOT_FOUND}", "Each one is listed in hearth.log."]


def test_a_name_another_program_wrote_stays_when_hearths_go(tmp_path):
    photo = tmp_path / "IMG_0008.jpg"
    _jpeg(photo, xmp=OTHER_PROGRAM_XMP.replace("<rdf:li>Wedding</rdf:li>",
                                               "<rdf:li>Wedding</rdf:li><rdf:li>Mum</rdf:li>"))
    pm.save_names(str(photo), [MUM, GRANDAD])
    assert px.keywords(pm.jpeg_xmp(_read(photo))) == ["Wedding", "Mum", "Grandad"]
    pm.save_names(str(photo), [])
    assert px.keywords(pm.jpeg_xmp(_read(photo))) == ["Wedding", "Mum"]


# ---------------------------------------------------------------- what Hearth knows

def _store_with_faces():
    np = pytest.importorskip("numpy")
    from hearth.apps.photos import faces
    from hearth.apps.photos.face_store import FaceStore
    from hearth.apps.photos.faces import FoundFace

    def face(seed: int, x: float) -> FoundFace:
        vector = np.random.default_rng(seed).normal(size=faces.EMBEDDING_SIZE).astype(np.float32)
        return FoundFace(box=(x, 0.3, 0.2, 0.2), score=0.9,
                         embedding=faces.to_bytes(vector / np.linalg.norm(vector)), crop=b"jpeg")
    store = FaceStore(":memory:")
    store.save_photo("/p/a.jpg", 100, 1.0, [face(1, 0.1), face(2, 0.5), face(3, 0.7)])
    store.save_photo("/p/b.jpg", 100, 1.0, [])
    return store


def test_only_checked_names_are_saved_into_photos():
    store = _store_with_faces()
    first, second, third = store.faces_in("/p/a.jpg")
    store.name_faces([first.id], "Mum")
    dad = store.add_person("Dad")
    store.db.execute("UPDATE faces SET person=?, status='suggested' WHERE id=?", (dad, second.id))
    store.tag_photos(["/p/b.jpg"], "Grandad")
    assert store.marks_to_save() == {"/p/a.jpg": [("Mum", first.box)],
                                     "/p/b.jpg": [("Grandad", None)]}
    # saying Dad is in the photo settles Hearth's guess of his face there
    store.tag_photos(["/p/a.jpg"], "Dad")
    assert store.marks_to_save()["/p/a.jpg"] == [("Mum", first.box), ("Dad", second.box)]
    assert store.tagged_in("/p/a.jpg") == []
    store.close()


def test_the_list_of_photos_with_names_saved_follows_them_and_isnt_rescanned():
    store = _store_with_faces()
    store.note_names_saved([("/p/a.jpg", "abc", (100, 1.0), (180, 1.0))])
    assert store.names_saved() == {"/p/a.jpg": ("abc", 180, 1.0)}
    assert store.needs_scan({"/p/a.jpg": (180, 1.0)}) == []      # bigger, but not looked at again
    store.move_paths([("/p/a.jpg", "/q/a.jpg")])
    assert list(store.names_saved()) == ["/q/a.jpg"]
    store.forget_everything()
    assert list(store.names_saved()) == ["/q/a.jpg"]          # so they can still be taken out
    store.note_names_saved([("/q/a.jpg", "", (180, 1.0), (100, 1.0))])
    assert store.names_saved() == {}
    store.close()


# ---------------------------------------------------------------- the button

def test_saving_names_from_the_people_window(app, photos, monkeypatch):
    pytest.importorskip("numpy")
    from conftest import wait_for

    store = photos.face_store
    jpegs = sorted(m.path for m in photos.items.values() if m.path.lower().endswith(".jpg"))
    first, second = jpegs[:2]
    store.tag_photos([first], "Janis Barnes")
    store.tag_photos([second], "Peter Cull")
    old_size = photos.items[first].size
    original = _read(first)
    photos.open_people()
    photos.start_saving_names()
    assert wait_for(app, lambda: photos.names_save is None)
    assert photos.names_outcome_counts == {pm.WRITTEN: 2, pm.UNCHANGED: 0, pm.SKIPPED: 0}
    assert px.keywords(pm.jpeg_xmp(_read(first)))[-1] == "Janis Barnes"
    assert pm.is_same_picture(original, _read(first))
    assert photos.items[first].size > old_size
    assert photos.catalog.get(first).size == os.path.getsize(first)  # not read again
    assert set(store.names_saved()) == {first, second}
    assert "Saved names into 2 photos." in photos.told[-1]
    assert photos.people_window.save_label.text() == "Saved names into 2 photos."
    # again: nothing to do; then someone is untagged and their name comes out
    store.untag_photo(second, store.person_named("Peter Cull"))
    photos.start_saving_names()
    assert wait_for(app, lambda: photos.names_save is None)
    assert photos.names_outcome_counts == {pm.WRITTEN: 1, pm.UNCHANGED: 1, pm.SKIPPED: 0}
    assert px.hearth_names(pm.jpeg_xmp(_read(second))) == []
    photos.start_saving_names(is_taking_out=True)
    assert wait_for(app, lambda: photos.names_save is None)
    assert _read(first) == original and store.names_saved() == {}
