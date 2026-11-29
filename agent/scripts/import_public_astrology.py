"""Import two user-approved public-domain originals; never synthesize passages.

Retain the complete downloaded text/license and cite original line locations.
Only books.db is written; no personal memory, vectors, or model calls.
"""
from bisect import bisect_right
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
from urllib.request import Request, urlopen

SOURCES = (
    {'id':'46963', 'title':'Sepharial — Astrology: How to Make and Read Your Own Horoscope (1920)',
     'author':'Sepharial (1864–1929)', 'edition':'1920 revised edition; Project Gutenberg transcription',
     'url':'https://www.gutenberg.org/cache/epub/46963/pg46963.txt',
     'catalog':'https://www.gutenberg.org/ebooks/46963',
     'filename':'Sepharial-Astrology-1920-pg46963.txt'},
    {'id':'70850', 'title':"Ptolemy — Tetrabiblos (J. M. Ashmand English translation, 1822)",
     'author':'Claudius Ptolemy; translator J. M. Ashmand', 'edition':'Ashmand 1822 translation; Project Gutenberg transcription',
     'url':'https://www.gutenberg.org/cache/epub/70850/pg70850.txt',
     'catalog':'https://www.gutenberg.org/ebooks/70850',
     'filename':'Ptolemy-Tetrabiblos-Ashmand-1822-astrology-pg70850.txt'},
)


def original_chunks(text: str) -> list[dict]:
    start=re.search(r'\*\*\* START OF THE PROJECT GUTENBERG EBOOK[^\n]*\*\*\*',text)
    end=re.search(r'\*\*\* END OF THE PROJECT GUTENBERG EBOOK[^\n]*\*\*\*',text)
    if not start or not end or end.start()<=start.end():
        raise ValueError('Not a complete verified Gutenberg text envelope')
    line_ends=[m.start() for m in re.finditer('\n',text)]
    body=text[start.end():end.start()]
    chunks=[]
    for p in re.finditer(r'\S[\s\S]*?(?=\n[ \t\r]*\n|\Z)',body):
        lo=start.end()+p.start(); hi=start.end()+p.end()
        # Ignore contents headings, tables, and front-matter scraps as evidence.
        if hi-lo<160 or len(re.findall(r'[A-Za-z]{3,}',text[lo:hi]))<20:
            continue
        while lo<hi:
            stop=min(hi,lo+1800)
            if stop<hi:
                boundary=text.rfind(' ',lo+1200,stop)
                if boundary>lo: stop=boundary
            part=text[lo:stop].strip()
            if len(part)>=100:
                chunks.append({'text':part,'line_start':bisect_right(line_ends,lo)+1,
                               'line_end':bisect_right(line_ends,stop)+1})
            lo=stop
    # Small synthetic/short chapters are still real text, not invented padding.
    if not chunks:
        content=body.strip()
        if content:
            chunks=[{'text':content,'line_start':bisect_right(line_ends,start.end())+1,
                     'line_end':bisect_right(line_ends,end.start())+1}]
    return chunks


def main():
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from fortune_agents.config import load_settings
    from fortune_agents.memory_db import MemoryDB
    settings=load_settings()
    if settings.book_db_path.resolve()==settings.memory_db_path.resolve():
        raise RuntimeError('Refusing to import public books into a personal memory database')
    folder=settings.books_dir/'public-domain-astrology'
    folder.mkdir(parents=True,exist_ok=True)
    downloaded=[]
    for source in SOURCES:
        target=folder/source['filename']
        if target.exists():
            raw=target.read_bytes()
        else:
            req=Request(source['url'],headers={'User-Agent':'WillFate-PublicDomainBookImport/1.0'})
            with urlopen(req,timeout=35) as response:
                if not response.geturl().startswith('https://www.gutenberg.org/'):
                    raise ValueError('Unexpected download host')
                raw=response.read(2_000_001)
        if len(raw)>2_000_000:
            raise ValueError('Book exceeds bounded text download size')
        text=raw.decode('utf-8-sig')
        chunks=original_chunks(text)
        if source['id'] not in text[:3000] or len(chunks)<20:
            raise ValueError('Book identity or readable body missing')
        downloaded.append((source,target,raw,chunks))
    db=MemoryDB(settings.book_db_path)
    try:
        # Existing source ids are reused; unrelated books are never overwritten.
        for source,target,raw,chunks in downloaded:
            if not target.exists(): target.write_bytes(raw)
            for index,chunk in enumerate(chunks):
                title=f"{source['title']} [original L{chunk['line_start']}–L{chunk['line_end']}]"
                db.upsert_chunk(str(target),title,index,chunk['text'])
            db.upsert_source_document(doc_uid='public-domain:gutenberg:'+source['id'],source_path=str(target),
                title=source['title'],extension='.txt',size_bytes=len(raw),status='indexed',
                extraction_method='public_domain_utf8_original',ocr_status='not_needed',chunk_count=len(chunks),
                warnings=[source['url'],'Historical text; not empirical validation of predictions.'])
            metadata={**source,'rights':'Public domain original; retain embedded Project Gutenberg license.',
                      'language':'English','machine_translation_indexed':False,'chunks':len(chunks),
                      'imported_at':datetime.now(timezone.utc).isoformat()}
            sidecar=target.with_suffix('.source.json')
            if not sidecar.exists(): sidecar.write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding='utf-8')
        db.commit()
    except Exception:
        db.conn.rollback()
        raise
    finally: db.close()
    print(json.dumps([{'title':s['title'],'chunks':len(c),'source':s['catalog']} for s,_,_,c in downloaded],ensure_ascii=False))


if __name__=='__main__': main()
