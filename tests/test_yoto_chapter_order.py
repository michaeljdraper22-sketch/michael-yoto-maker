"""Regression tests for positional Yoto chapter/track keys.

The He Is Risen card exposed this with 31 single-track chapters: keys
ch-1-1, ch-1-2, ... ch-1-31 put ch-1-10..ch-1-19 before ch-1-2 when sorted
as strings.  Positional keys must sort the same way as the chapters array.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from service import yoto


def _payload(count, card_index=1):
    tracks = [
        {"number": i, "title": f"Story {i}", "sha": f"sha{i}", "duration": i}
        for i in range(1, count + 1)
    ]
    return yoto.build_content_payload(
        "Ordering test", [{"index": card_index, "tracks": tracks}], {})


def test_keys_sort_in_playback_order_at_every_boundary():
    # 9 -> 10 crosses the single-digit boundary; 99 -> 100 crosses two digits.
    for count in (1, 9, 10, 31, 99, 100):
        payload = _payload(count)
        chapters = payload["content"]["chapters"]
        chapter_keys = [c["key"] for c in chapters]
        track_keys = [c["tracks"][0]["key"] for c in chapters]

        assert chapter_keys == sorted(chapter_keys), (count, chapter_keys)
        assert track_keys == sorted(track_keys), (count, track_keys)
        assert len(set(chapter_keys)) == count
        assert len(set(track_keys)) == count
        assert [c["title"] for c in chapters] == [
            f"Story {i}" for i in range(1, count + 1)]
        assert [c["overlayLabel"] for c in chapters] == [
            str(i) for i in range(1, count + 1)]


def test_key_width_survives_a_hundred_chapters():
    keys = [yoto.positional_key("ch", 1, i, 100) for i in range(1, 101)]
    assert keys[0] == "ch-1-001"
    assert keys[8] == "ch-1-009"
    assert keys[9] == "ch-1-010"
    assert keys[-1] == "ch-1-100"
    assert keys == sorted(keys)


def test_he_is_risen_31_chapters_gain_two_digit_keys():
    chapters = _payload(31)["content"]["chapters"]
    assert chapters[0]["key"] == "ch-1-01"
    assert chapters[0]["tracks"][0]["key"] == "tr-1-01"
    assert chapters[9]["key"] == "ch-1-10"
    assert chapters[30]["key"] == "ch-1-31"
    assert chapters[30]["tracks"][0]["key"] == "tr-1-31"


if __name__ == "__main__":
    failed = 0
    tests = [value for name, value in sorted(globals().items())
             if name.startswith("test_") and callable(value)]
    for test in tests:
        try:
            test()
            print("PASS", test.__name__)
        except Exception as exc:  # noqa: BLE001
            failed += 1
            import traceback
            print("FAIL", test.__name__, repr(exc))
            traceback.print_exc()
    print(f"{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
