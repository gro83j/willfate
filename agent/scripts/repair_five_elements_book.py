"""Repair the existing failed scanned book only; never rebuild the whole library."""
from pathlib import Path
import argparse
import json
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fortune_agents.book_ingest import BookIngestor
from fortune_agents.config import load_settings
from fortune_agents.memory_db import MemoryDB
from fortune_agents.retriever import HybridRetriever


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--commit', action='store_true')
    parser.add_argument('--diagnose', action='store_true')
    args = parser.parse_args()
    if args.diagnose:
        import faulthandler
        faulthandler.dump_traceback_later(25, repeat=True)
    os.environ['OMP_THREAD_LIMIT'] = '1'
    os.environ['DESTINY_AUTO_DOWNLOAD_TESSDATA'] = 'false'
    os.environ['DESTINY_IMAGE_OCR_UPSCALE_MIN'] = '900'
    os.environ['DESTINY_IMAGE_OCR_MAX_SIDE'] = '1800'
    settings = load_settings()
    db = MemoryDB(settings.book_db_path)
    row = db.conn.execute("SELECT * FROM source_documents WHERE title LIKE '五行大义%' LIMIT 1").fetchone()
    if row is None:
        raise SystemExit('Book is not registered')
    source = Path(row['source_path'])
    if not source.resolve().is_relative_to(settings.books_dir.resolve()):
        raise SystemExit('Book source is outside the configured library')
    if row['chunk_count'] and row['status'] == 'indexed':
        print(json.dumps({'status':'already_indexed', 'chunks':row['chunk_count']}, ensure_ascii=False))
        return
    import fitz
    from PIL import Image
    ingestor = BookIngestor(settings)
    out = settings.memory_dir / 'ingest' / 'five-elements-repair'
    out.mkdir(parents=True, exist_ok=True)
    # Existing per-page OCR is reused so an interrupted repair does not restart.
    with fitz.open(source) as document:
        pages = range(len(document)) if args.commit else (10, 30)
        errors = []
        for index in pages:
            cache = out / f'page-{index + 1:04d}.txt'
            cached = cache.read_text(encoding='utf-8') if cache.exists() else ''
            if not args.commit or not cache.exists() or not ingestor.is_usable_ocr_page_text(cached):
                pix = document[index].get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                image = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
                text, warnings = ingestor._ocr_image_from_pil(image, context=f'page {index + 1}', fast=True)
                if any(any(code in message.lower() for code in ('timeout', 'error', 'empty text')) for message in warnings):
                    errors.append(index + 1)
                    continue
                if not ingestor.is_usable_ocr_page_text(text):
                    errors.append(index + 1)
                    continue
                cache.write_text(text, encoding='utf-8')
            if not args.commit:
                print(json.dumps({'page':index + 1,'sample':cache.read_text(encoding='utf-8')[:700]}, ensure_ascii=False), flush=True)
            elif index % 20 == 0:
                print(f'OCR {index + 1}/{len(document)}', flush=True)
        if not args.commit:
            return
        if len(errors) > max(3, len(document) // 10):
            raise SystemExit(f'OCR incomplete on pages {errors}; existing database left unchanged')
        texts = [f'【扫描页 {i + 1}】\n' + (out / f'page-{i + 1:04d}.txt').read_text(encoding='utf-8') for i in range(len(document)) if i + 1 not in errors]
    text = '\n\n'.join(texts)
    if ingestor._cjk_count(text) < 3000:
        raise SystemExit('OCR quality too low; database left unchanged')
    backup = settings.memory_dir / 'backups' / 'capability-upgrade-20260916' / 'five-elements-source.json'
    backup.parent.mkdir(parents=True, exist_ok=True)
    if not backup.exists():
        backup.write_text(json.dumps(dict(row), ensure_ascii=False, indent=2), encoding='utf-8')
    chunks = []
    for page_text in texts:
        page_marker, body = page_text.split('\n', 1)
        chunks.extend(page_marker + '\n' + chunk for chunk in HybridRetriever.chunk_text(body, settings.chunk_size, settings.chunk_overlap))
    with db.conn:
        for index, chunk in enumerate(chunks):
            db.upsert_chunk(str(source), row['title'], index, chunk)
        warnings = ['扫描件OCR，引用需核对原页；未声称人工校勘']
        if errors:
            warnings.append(f'空白或无法可靠识别的页面已排除：{errors}')
        db.conn.execute("UPDATE source_documents SET status='indexed', chunk_count=?, extraction_method='pdf-ocr-repaired', ocr_status=?, ocr_pages=?, error_text='', warnings_json=?, last_indexed_at=datetime('now') WHERE doc_uid=?", (len(chunks), 'partial' if errors else 'done', len(texts), json.dumps(warnings, ensure_ascii=False), row['doc_uid']))
    print(json.dumps({'status':'indexed','pages':len(texts),'excluded_pages':errors,'chunks':len(chunks)}, ensure_ascii=False), flush=True)
    db.close()


if __name__ == '__main__':
    main()
