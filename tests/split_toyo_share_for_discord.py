"""Split the curated share ZIP into Discord-friendly binary parts and verify rejoin."""
from pathlib import Path
import hashlib
import shutil
import sys

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "deliverables" / "TOYO-Maker-Share-2026-12-30.zip"
OUT = ROOT / "deliverables" / "TOYO-Maker-Discord-Parts-2026-12-30"
PART = 8_000_000  # decimal 8 MB: below Discord's standard 10 MB free upload limit and 8 MiB


def sha(p):
    h = hashlib.sha256()
    with p.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def main():
    if not SRC.is_file():
        raise SystemExit(f"Missing {SRC}; run tests/build_toyo_share_folder.py first")
    if OUT.exists():
        if OUT.resolve().parent != (ROOT / "deliverables").resolve() or OUT.name != "TOYO-Maker-Discord-Parts-2026-12-30":
            raise SystemExit("Unexpected output path")
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    original_hash = sha(SRC)
    data = SRC.read_bytes()
    assert len(data) == 30_636_857 and original_hash == "08897da52a82b0555f44398b8681d5ae3eec7cd475c1e79ce5661967ca2a0392"
    parts = []
    for i, offset in enumerate(range(0, len(data), PART), start=1):
        chunk = data[offset:offset + PART]
        p = OUT / f"{SRC.name}.{i:03d}"
        p.write_bytes(chunk)
        assert len(chunk) <= PART
        parts.append(p)
    # Independent rejoin: concatenate in filename order, then verify exact whole-ZIP SHA-256.
    rebuilt = b"".join(p.read_bytes() for p in sorted(OUT.glob(SRC.name + ".*")))
    assert hashlib.sha256(rebuilt).hexdigest() == original_hash and rebuilt == data
    sums = "\n".join(f"{sha(p)}  {p.name}" for p in parts) + "\n"
    (OUT / "PARTS-SHA256SUMS.txt").write_text(sums, encoding="ascii", newline="\n")
    message = f"""TOYO Maker - complete handoff - {len(parts)} parts

Please download ALL {len(parts)} files into the same folder, then reassemble the original ZIP before opening it. Do not extract the parts individually.

Part names:
TOYO-Maker-Share-2026-12-30.zip.001  ({parts[0].stat().st_size:,} bytes)
TOYO-Maker-Share-2026-12-30.zip.002  ({parts[1].stat().st_size:,} bytes)
TOYO-Maker-Share-2026-12-30.zip.003  ({parts[2].stat().st_size:,} bytes)
TOYO-Maker-Share-2026-12-30.zip.004  ({parts[3].stat().st_size:,} bytes)

Windows PowerShell - run in the folder with the parts:
```powershell
$d=$PWD; $o=[IO.File]::Create("$d\\TOYO-Maker-Share-2026-12-30.zip"); try {{ Get-ChildItem "$d\\TOYO-Maker-Share-2026-12-30.zip.00*" | Sort-Object Name | ForEach-Object {{ $i=[IO.File]::OpenRead($_.FullName); try {{ $i.CopyTo($o) }} finally {{ $i.Dispose() }} }} }} finally {{ $o.Dispose() }}
Get-FileHash "$d\\TOYO-Maker-Share-2026-12-30.zip" -Algorithm SHA256
```

macOS/Linux:
```
cat TOYO-Maker-Share-2026-12-30.zip.00{{1,2,3,4}} > TOYO-Maker-Share-2026-12-30.zip
shasum -a 256 TOYO-Maker-Share-2026-12-30.zip
```

Expected ZIP SHA-256:
{original_hash}

After rejoining, extract the ZIP and open READ-ME-FIRST.txt. Start with the master report PDF in 01-Master-Report. The ZIP contains the report, browser build, source/review bundle, new icon candidates and original M1 print-review materials. No raw audiobooks, live credentials or tokens are included.
"""
    # Ensure Discord-friendly ASCII and keep below the 2,000-character message limit.
    message = message.encode("ascii", "replace").decode("ascii")
    assert len(message) < 2000, len(message)
    (OUT / "DISCORD-MESSAGE.txt").write_text(message, encoding="ascii", newline="\n")
    print("SOURCE", SRC.name, len(data), "bytes", original_hash)
    print("PARTS", len(parts), "· total", sum(p.stat().st_size for p in parts), "bytes")
    for p in parts:
        print(f"{p.name}  {p.stat().st_size:,} bytes  {sha(p)}")
    print("REJOIN SHA-256 VERIFIED", original_hash)
    print("DISCORD MESSAGE", len(message), "characters (under 2000)")
    print("OUTPUT", OUT)


if __name__ == "__main__":
    main()
