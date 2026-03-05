#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import cv2
import imagehash
import numpy as np
import pytesseract
from PIL import Image

IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}


@dataclass
class CatalogCrop:
    page_path: Path
    code: str
    crop_path: Path
    hash_value: imagehash.ImageHash


@dataclass
class MatchResult:
    product_path: Path
    code: str
    score: float
    catalog_crop_path: Path


def list_images(directory: Path) -> list[Path]:
    return sorted([p for p in directory.iterdir() if p.suffix.lower() in IMG_EXTS and p.is_file()])


def sanitize_code(code: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9\-_]", "", code.upper())
    return cleaned.strip("-_")


def detect_candidate_boxes(image: np.ndarray) -> list[tuple[int, int, int, int]]:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blur, 50, 120)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (7, 7))
    dilated = cv2.dilate(edges, kernel, iterations=2)

    contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    h, w = gray.shape
    page_area = h * w
    boxes: list[tuple[int, int, int, int]] = []
    for cnt in contours:
        x, y, bw, bh = cv2.boundingRect(cnt)
        area = bw * bh
        if area < page_area * 0.005:
            continue
        if area > page_area * 0.6:
            continue
        ratio = bw / max(1, bh)
        if ratio < 0.35 or ratio > 3.2:
            continue
        boxes.append((x, y, bw, bh))

    boxes = sorted(boxes, key=lambda b: b[2] * b[3], reverse=True)
    kept: list[tuple[int, int, int, int]] = []
    for b in boxes:
        if all(iou(b, k) < 0.35 for k in kept):
            kept.append(b)
    return kept


def iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ax1, ay1, aw, ah = a
    bx1, by1, bw, bh = b
    ax2, ay2 = ax1 + aw, ay1 + ah
    bx2, by2 = bx1 + bw, by1 + bh

    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0, ix2 - ix1), max(0, iy2 - iy1)
    inter = iw * ih
    if inter == 0:
        return 0.0
    union = aw * ah + bw * bh - inter
    return inter / union


def ocr_codes_around_box(
    image: np.ndarray, box: tuple[int, int, int, int], code_pattern: re.Pattern[str]
) -> list[str]:
    x, y, bw, bh = box
    h, w, _ = image.shape

    pad = int(min(w, h) * 0.02)
    rx1 = max(0, x - pad)
    ry1 = max(0, y + bh)
    rx2 = min(w, x + bw + pad)
    ry2 = min(h, y + bh + int(bh * 0.45))

    if ry2 <= ry1:
        ry1 = max(0, y - pad)
        ry2 = min(h, y + bh + pad)
        rx1 = min(w, x + bw)
        rx2 = min(w, x + bw + int(bw * 0.6))

    region = image[ry1:ry2, rx1:rx2]
    if region.size == 0:
        return []

    gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
    gray = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    text = pytesseract.image_to_string(gray, config="--oem 3 --psm 6")

    found = [sanitize_code(m.group(1)) for m in code_pattern.finditer(text)]
    return [f for f in found if len(f) >= 4]


def build_catalog_crops(
    catalog_paths: Iterable[Path],
    crop_cache_dir: Path,
    code_pattern: re.Pattern[str],
) -> list[CatalogCrop]:
    crop_cache_dir.mkdir(parents=True, exist_ok=True)
    crops: list[CatalogCrop] = []

    for page_idx, page_path in enumerate(catalog_paths, start=1):
        image = cv2.imread(str(page_path))
        if image is None:
            print(f"[WARN] 画像を開けません: {page_path}")
            continue

        boxes = detect_candidate_boxes(image)
        for box_idx, box in enumerate(boxes, start=1):
            x, y, bw, bh = box
            patch = image[y : y + bh, x : x + bw]
            codes = ocr_codes_around_box(image, box, code_pattern)
            if not codes:
                continue

            code = codes[0]
            crop_name = f"p{page_idx:03d}_b{box_idx:03d}_{code}.png"
            crop_path = crop_cache_dir / crop_name
            cv2.imwrite(str(crop_path), patch)

            hash_value = imagehash.phash(Image.fromarray(cv2.cvtColor(patch, cv2.COLOR_BGR2RGB)))
            crops.append(
                CatalogCrop(
                    page_path=page_path,
                    code=code,
                    crop_path=crop_path,
                    hash_value=hash_value,
                )
            )

    return crops


def match_products(
    product_paths: Iterable[Path],
    catalog_crops: list[CatalogCrop],
    min_score: float,
) -> list[MatchResult]:
    results: list[MatchResult] = []
    if not catalog_crops:
        return results

    for product_path in product_paths:
        try:
            ph = imagehash.phash(Image.open(product_path).convert("RGB"))
        except Exception:
            print(f"[WARN] 商品画像を処理できません: {product_path}")
            continue

        best: CatalogCrop | None = None
        best_dist = 999
        for crop in catalog_crops:
            dist = ph - crop.hash_value
            if dist < best_dist:
                best_dist = dist
                best = crop

        score = 1.0 - (best_dist / 64.0)
        if best and score >= min_score:
            results.append(
                MatchResult(
                    product_path=product_path,
                    code=best.code,
                    score=score,
                    catalog_crop_path=best.crop_path,
                )
            )
    return results


def write_map_csv(matches: list[MatchResult], output_map: Path) -> None:
    output_map.parent.mkdir(parents=True, exist_ok=True)
    with output_map.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["product_path", "code", "score", "catalog_crop_path"])
        for m in sorted(matches, key=lambda x: x.product_path.name):
            w.writerow([str(m.product_path), m.code, f"{m.score:.4f}", str(m.catalog_crop_path)])


def resolve_unique_target(target: Path) -> Path:
    if not target.exists():
        return target
    stem = target.stem
    suffix = target.suffix
    parent = target.parent
    n = 2
    while True:
        candidate = parent / f"{stem}_{n:02d}{suffix}"
        if not candidate.exists():
            return candidate
        n += 1


def apply_rename(matches: list[MatchResult], move: bool = False, renamed_dir: Path | None = None) -> None:
    used_names: dict[str, int] = {}
    if renamed_dir:
        renamed_dir.mkdir(parents=True, exist_ok=True)

    for m in sorted(matches, key=lambda x: x.product_path.name):
        stem = sanitize_code(m.code)
        count = used_names.get(stem, 0)
        used_names[stem] = count + 1

        suffix = "" if count == 0 else f"_{count+1:02d}"
        filename = f"{stem}{suffix}{m.product_path.suffix.lower()}"
        base_target = (renamed_dir / filename) if renamed_dir else m.product_path.with_name(filename)
        target = resolve_unique_target(base_target)

        if target == m.product_path:
            print(f"[SKIP] 既に同名: {target.name}")
            continue

        if move:
            shutil.move(str(m.product_path), str(target))
        elif renamed_dir:
            shutil.copy2(str(m.product_path), str(target))
        else:
            m.product_path.rename(target)
        print(f"[OK] {m.product_path.name} -> {target}")


def make_zip(source_dir: Path, zip_path: Path) -> Path:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    base_name = str(zip_path.with_suffix(""))
    archive = shutil.make_archive(base_name, "zip", root_dir=str(source_dir))
    return Path(archive)


def read_map_csv(path: Path) -> list[MatchResult]:
    matches: list[MatchResult] = []
    with path.open("r", encoding="utf-8") as f:
        r = csv.DictReader(f)
        for row in r:
            matches.append(
                MatchResult(
                    product_path=Path(row["product_path"]),
                    code=row["code"],
                    score=float(row.get("score", 1.0)),
                    catalog_crop_path=Path(row.get("catalog_crop_path", "")),
                )
            )
    return matches


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="カタログ参照で商品画像を品番リネームする")
    p.add_argument("--catalog-dir", type=Path, help="カタログページPNGディレクトリ")
    p.add_argument("--product-dir", type=Path, required=True, help="商品画像ディレクトリ")
    p.add_argument("--crop-cache-dir", type=Path, default=Path("./.catalog_crops"))
    p.add_argument("--output-map", type=Path, default=Path("./rename_map.csv"))
    p.add_argument("--apply-map", type=Path, help="既存マッピングCSVを適用")
    p.add_argument("--code-regex", default=r"([A-Z0-9][A-Z0-9\-]{3,})")
    p.add_argument("--min-score", type=float, default=0.45)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--move", action="store_true", help="renameの代わりにmoveを使う")
    p.add_argument("--renamed-dir", type=Path, help="リネーム後の画像を別ディレクトリに出力（元画像は保持）")
    p.add_argument("--zip-renamed", type=Path, help="--renamed-dir の内容をzip化する出力パス")
    return p.parse_args()


def main() -> None:
    args = parse_args()

    if args.zip_renamed and not args.renamed_dir:
        raise SystemExit("--zip-renamed を使う場合は --renamed-dir も指定してください")

    if args.apply_map:
        matches = read_map_csv(args.apply_map)
        if args.dry_run:
            for m in matches:
                print(f"[DRY] {m.product_path.name} -> {m.code}{m.product_path.suffix.lower()} ({m.score:.3f})")
            return
        apply_rename(matches, move=args.move, renamed_dir=args.renamed_dir)
        if args.zip_renamed:
            archive = make_zip(args.renamed_dir, args.zip_renamed)
            print(f"[INFO] ZIP作成: {archive}")
        return

    if not args.catalog_dir:
        raise SystemExit("--apply-map を使わない場合は --catalog-dir が必要です")

    catalog_paths = list_images(args.catalog_dir)
    product_paths = list_images(args.product_dir)

    if not catalog_paths:
        raise SystemExit(f"カタログ画像が見つかりません: {args.catalog_dir}")
    if not product_paths:
        raise SystemExit(f"商品画像が見つかりません: {args.product_dir}")

    pattern = re.compile(args.code_regex)
    crops = build_catalog_crops(catalog_paths, args.crop_cache_dir, pattern)
    print(f"[INFO] カタログ切り出し候補: {len(crops)}")

    matches = match_products(product_paths, crops, args.min_score)
    print(f"[INFO] マッチ件数: {len(matches)} / {len(product_paths)}")

    write_map_csv(matches, args.output_map)
    print(f"[INFO] マッピングCSVを書き出し: {args.output_map}")

    if args.dry_run:
        for m in sorted(matches, key=lambda x: x.product_path.name):
            print(f"[DRY] {m.product_path.name} -> {m.code}{m.product_path.suffix.lower()} ({m.score:.3f})")
        return

    apply_rename(matches, move=args.move, renamed_dir=args.renamed_dir)
    if args.zip_renamed:
        archive = make_zip(args.renamed_dir, args.zip_renamed)
        print(f"[INFO] ZIP作成: {archive}")


if __name__ == "__main__":
    main()
