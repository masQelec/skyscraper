# masQelec GamingCloud editorial pipeline

## Baseline

- Upstream Skyscraper: 3.21.2.
- Base commit: bcc67fd7ed8343194225d5287550dfdbf56e1390.
- Libretro database: ebd053693daaf0b355afad39ef9a0d4d0c892f2f.
- Target: Ubuntu editorial preparation for KodiELEC NG/NE.
- Cloud integration: C13 incremental editorial schema 2.

## Source modifications

ScreenScraper gameplay screenshots use ss only.
Title screenshots are excluded.

Arcade marquee is a fallback when wheel artwork
is unavailable.

## Editorial profile

- Spanish metadata, with English fallback.
- Front cover: maximum 600x600.
- Gameplay screenshot: maximum 640x480.
- Transparent logo: maximum 600x240.
- Preserve aspect ratio and transparency.
- No videos, manuals, fanart or 3D covers.

## Components

- gamingcloud-planner.py: incremental SQLite inventory.
- gamingcloud-worker.py: authenticated inventory,
  scraping, revision validation and receipt recovery.
- prepare-skyscraper-editorial.py: editorial conversion.
- test_gamingcloud_worker.py: regression tests.

## R26 validation

- Inventory: 3489 games.
- READY: 3401.
- Partial deliveries: 34.
- No editorial delivery: 54.
- Historical receipts: 186.
- Duplicate deliveries: 50, identical content.
- Consolidated games: 3435.
- Image references: 10271.
- Unique image objects: 9722.
- Unique image bytes: 449373203.
- Consolidated bytes: 478954538.
- C13 batches: 8.

Inventory generation:

f7bdec348cac149f247f4daf82620f54d60829509f2036a2f5d2cc9f302ce73e

## Receipt recovery

Known historical receipt policies are accepted
only after delivery and revision validation.

READY deliveries must not be degraded by partial
historical receipts.

Prefer READY, then fewer missing fields, then
the lexicographically earliest receipt path.

Forward and reverse replay of all 186 receipts
produced the same 3435 selected references.

## Rebuild prerequisites

Validated environment:
Ubuntu 26.04, GCC 15.2, Qt 6.10.2,
qmake6, Python 3, Pillow and 7-Zip.

Use the upstream build instructions and the
source changes retained in this repository.

Typical build:

    qmake6
    make -j4

Regression:

    python3 -B -m unittest discover \
        -s tools -p 'test_gamingcloud_worker.py' -v

Reference installed Skyscraper SHA256:

3e18b2c016853d5b551e06a013b5edfdd6a7e4b102292a531c35c9faae3b1829

A clean rebuild and binary reproducibility
have not yet been independently verified.

## Operational constraints

- MASTER authenticated inventory is authoritative.
- Do not rescrape unchanged READY games.
- Preserve historical receipts and original deliveries.
- Do not distribute credentials or private caches.
- GamingCloud access must remain read-only during scraping.
- Publication requires C13 validation and authorization.
- Redistribution rights are not established by this report.

## Pending integration

- Cloud C13 importer validation.
- Physical MASTER NG validation.
- Physical NE validation.
- Automated incremental maintenance.
