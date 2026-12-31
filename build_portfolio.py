"""Build the public portfolio from existing pages and user-uploaded project files.

Uploads from the owner's GitHub account are the only source of new content.
No external requests, embedded access tokens, or third-party APIs.
"""
from pathlib import Path
from html import escape
import argparse, hashlib, json, math, re, shutil, subprocess
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent
IMAGES = {'.jpg', '.jpeg', '.jfif', '.png', '.webp'}
VIDEO = {'.mp4', '.mov', '.webm'}
CATEGORIES = {'photography': ('products', 'v2-grid-photos'), 'reels': ('reels', 'media-grid reels-grid'), 'design': ('design', 'v2-grid-design')}
LIMIT = 25 * 1024 * 1024


def run(args):
    return subprocess.check_output(args, stderr=subprocess.PIPE)


def probe(path):
    return json.loads(run(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(path)]))


PHOTO_TITLES = {
    '8ea49bdd5e7879ef0e598b42255225ff0917072b976499f5b13999d1b1f2bb37': ('Festive Cookie Styling', 'تصوير الكوكيز بأجواء احتفالية'),
    '5e31899ca5a7dd83728b8cfd3f6dc5630edef33170c508cc48ba8d9fd988a5a8': ('Sushi Presentation', 'تقديم السوشي بأسلوب أنيق'),
    '22af4d8ba60b0c80c7d4c4048c8cddd891d8466864979fce3f14703365b5da1d': ('Sushi Flat Lay', 'تصوير السوشي من الأعلى'),
    '26cf89cf942b5a41dc687ac90b50acec859cb986acb6f82219919b66f1a3cf90': ('Loaded Fries On the Go', 'تصوير البطاطا بالصلصات داخل السيارة'),
    '511e38736402dae68b74d0bf13a3ce19bbea0b9fe1c4c192c4605ff9e4954be4': ('Sandwich Lifestyle Shot', 'تصوير الساندويش بأسلوب لايف ستايل'),
    '8921fb95bc59932fa71349e1881639b395ec266cac19e9be08c841ef454176e4': ('Layered Jewelry Editorial', 'تصوير وتنسيق قطع المجوهرات'),
    'ad5676f9568b564f17923a470df39300be79f742e6eb4a883c956df2ab542ed9': ('Gold Jewelry by the Pool', 'تصوير المجوهرات بجانب المسبح'),
    'a4fe1336c33a0b00c2c806942020df050cb9ffc8e74a03ea3e523788dc4814d2': ('Statement Ring on Red', 'تصوير خاتم على خلفية حمراء'),
    'd93a7c805933d3869f735fccf5225ab69e6ca3c53d2bd73577c821a96b85e6ca': ('Minimal Gold Rings and Bracelet', 'تصوير خواتم وسوار ذهبي'),
    'df89c45cbea8f408acb2b55d5768f67f7926abdc0650cb78a9e18d9879df4593': ('Gold Chain Bracelet', 'تصوير سوار بسلسلة ذهبية'),
    '1ebc6db4a35738cd745a6779acffffbfbdbd7a699871a617c298c2aa102e9e5e': ('Gold Earrings in a Mirror', 'تصوير أقراط ذهبية في المرآة'),
    '1557b265bad7280e161ed73a55c32e82806f48d1bed1afdb1c7a6a873d62e3a6': ('Gemstone Earrings in a Mirror', 'تصوير أقراط بالأحجار الملونة في المرآة'),
    '219a71c0c562dc9a6d155c4540efd62d5d4e15fc89e7adcd14dc166f74ee876e': ('Gold Pendant Necklace', 'تصوير قلادة ذهبية'),
}

def title_for(path, ar):
    if path.parent.name == "photography":
        photo_title = PHOTO_TITLES.get(hashlib.sha256(path.read_bytes()).hexdigest())
        if photo_title: return photo_title[int(ar)]
    parts = [p.strip() for p in path.stem.split(' -- ', 1)]
    title = parts[1] if ar and len(parts) == 2 and parts[1] else parts[0]
    return title.strip()[:140] or ('عمل جديد' if ar else 'New work')


def key_for(path, category):
    return hashlib.sha256((category+'/'+path.name).encode()).hexdigest()[:24]


def uploaded(root, category):
    folder = root / 'uploads' / category
    if not folder.exists(): return []
    files = [f for f in folder.iterdir() if f.is_file() and not f.is_symlink() and not f.name.startswith('.') and f.suffix.lower() not in {'.md','.txt'}]
    valid = VIDEO if category == 'reels' else IMAGES
    if any(f.suffix.lower() not in valid or f.stat().st_size > LIMIT or f.stat().st_size == 0 for f in files):
        raise ValueError(f'Unsupported or oversized file in uploads/{category}; use image files or MP4 videos up to 25 MiB as appropriate.')
    # Deterministic order; filenames can begin with YYYY-MM-DD to order work by date.
    ordered = sorted(files, key=lambda f:f.name.casefold(), reverse=True)
    if category == 'photography':
        seen = set(); unique = []
        for f in ordered:
            digest = hashlib.sha256(f.read_bytes()).hexdigest()
            if digest not in seen: unique.append(f); seen.add(digest)
        return unique
    return ordered


def prepare_image(src, out, category):
    # Verify the file decodes as an image rather than publishing arbitrary markup.
    info = probe(src); streams = info.get('streams', [])
    if not streams or streams[0].get('codec_name') not in {'mjpeg','png','webp'}:
        raise ValueError(f'Not a supported image: {src.name}')
    name = 'upload-'+key_for(src, category)+('.jpg' if src.suffix.lower() == '.jfif' else src.suffix.lower())
    # Keep supplied pixels and original file bytes; cards use the existing layout.
    shutil.copyfile(src, out/name)
    return {'src':name,'file':src}


def prepare_reel(src, out):
    data=probe(src); streams=data.get('streams',[])
    video=next((x for x in streams if x.get('codec_type')=='video'),None)
    if not video: raise ValueError(f'Not a video: {src.name}')
    secs=float(data.get('format',{}).get('duration',0))
    if not math.isfinite(secs) or secs<=0: raise ValueError(f'Invalid video duration: {src.name}')
    key='upload-'+key_for(src,'reels'); destination=out/(key+'.mp4'); poster=out/(key+'.jpg')
    sound=[s for s in streams if s.get('codec_type')=='audio']; compatible=(video.get('codec_name')=='h264' and video.get('pix_fmt') in ('yuv420p','yuvj420p') and all(s.get('codec_name')=='aac' for s in sound))
    # Remux compatible clips with fast-start, or convert only to support phone playback.
    cmd=['ffmpeg','-nostdin','-v','error','-y','-i',str(src),'-map','0:v:0','-map','0:a:0?']
    if compatible: cmd+=['-c','copy']
    else: cmd+=['-c:v','libx264','-preset','fast','-crf','22','-pix_fmt','yuv420p','-vf','scale=trunc(iw/2)*2:trunc(ih/2)*2','-c:a','aac','-b:a','128k','-threads','2']
    run(cmd+['-movflags','+faststart',str(destination)])
    # Select a frame inside the actual submitted clip. Overlay/title are the same CSS used by existing covers.
    seek=min(max(secs*.28,.05),3.0,secs*.85)
    run(['ffmpeg','-nostdin','-v','error','-y','-ss',f'{seek:.3f}','-i',str(destination),'-frames:v','1','-vf','scale=900:1000:force_original_aspect_ratio=decrease','-q:v','3','-threads','2',str(poster)])
    if not poster.exists() or not poster.stat().st_size: raise ValueError(f'Could not create video cover: {src.name}')
    return {'src':destination.name,'poster':poster.name,'secs':secs,'file':src}


def image_card(item, ar, category):
    t=escape(title_for(item['file'],ar),quote=True); src=escape(item['src'],quote=True)
    desc = '<p>'+('مشروع تصميم' if ar else 'Design project')+'</p>' if category=='design' else ''
    return f'<a class="v2-feature-card" href="{src}" target="_blank" rel="noopener noreferrer"><div class="v2-photo"><img loading="lazy" decoding="async" src="{src}" alt="{t}"></div><div><h3>{t}</h3>{desc}</div></a>'


def reel_card(item, ar):
    title=title_for(item['file'],ar); t=escape(title,quote=True); parts=title.split(' | ',1); name=escape(parts[0]); sub=escape(parts[1]) if len(parts)==2 else ''
    src=escape(item['src'],quote=True); poster=escape(item['poster'],quote=True); d=round(item['secs']); duration=f'{d//60:02d}:{d%60:02d}'
    play='تشغيل الفيديو' if ar else 'Play video'; kind='فيديو وريلز' if ar else 'VIDEO & REELS'; mark='معرض الأعمال' if ar else 'PORTFOLIO'; close='عودة للغلاف' if ar else 'Back to cover'
    return f'''<article class="reel-project" data-video-card><button type="button" class="reel-cover-button" data-play-reel aria-label="{play}: {t}"><span class="reel-visual"><img loading="lazy" decoding="async" src="{poster}" alt=""><span class="reel-mark"><b>WB</b><span>{mark}</span></span><span class="reel-duration">{duration}</span></span><span class="reel-cover-footer"><span><span class="reel-cover-type">{kind}</span><span class="reel-cover-name">{name}</span>{('<span class="reel-cover-subtitle">'+sub+'</span>') if sub else ''}</span><span class="reel-play-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.45"><circle cx="12" cy="12" r="10"/><path fill="currentColor" stroke="none" d="m10 7 7 5-7 5z"/></svg></span></span></button><div class="reel-player" data-reel-player hidden><video controls playsinline preload="none" poster="{poster}" src="{src}" aria-label="{t}"></video><p class="reel-player-status" role="status"></p><div class="reel-player-caption"><strong>{t}</strong><button class="btn secondary reel-close" type="button" data-close-reel>{close}</button></div></div></article>'''


def sanitize_page(text):
    # Old hosting injected its security telemetry into exported HTML. It has no place on this independent static site.
    return re.sub(r'<script\b[^>]*>(?:(?!</script>).)*?window\.__CF\$cv\$?params(?:(?!</script>).)*?</script>', '', text, flags=re.S)


class Refs(HTMLParser):
    def __init__(self): super().__init__(convert_charrefs=True);self.refs=[]
    def handle_starttag(self, tag, attrs):
        self.refs.extend(v for k,v in attrs if k in ('href','src','poster') and v)


def validate(out):
    for page in out.glob('*.html'):
        content=page.read_text(encoding='utf-8'); p=Refs(); p.feed(content)
        for ref in p.refs:
            u=urlsplit(ref)
            if not u.path or u.scheme or u.netloc: continue
            target=out/unquote(u.path.lstrip('/'))
            if not target.is_file(): raise ValueError(f'{page.name}: missing {ref}')
        if 'chatgpt.site' in content or '/analytics/visit' in content or 'window.__CF$cv$params' in content:
            raise ValueError('Site must be independent of the old hosting: '+page.name)
    if not (out/'index.html').exists() or not (out/'ar.html').exists(): raise ValueError('Missing bilingual home')


def build(root, out):
    if out.exists(): shutil.rmtree(out)
    out.mkdir(parents=True)
    # Copy the published pages and media exactly; do not publish scripts, README files, or administrative files.
    for f in root.iterdir():
        if not f.is_file() or f.is_symlink(): continue
        if f.suffix=='.html': (out/f.name).write_text(sanitize_page(f.read_text(encoding='utf-8')),encoding='utf-8')
        elif f.name=='.nojekyll' or (f.name.startswith(('media_','poster_','category-art_','hero-art_')) and f.suffix.lower() in IMAGES|VIDEO|{'.svg'}): shutil.copyfile(f,out/f.name)
    for category,(slug,grid) in CATEGORIES.items():
        files=uploaded(root,category)
        prepared=[prepare_reel(f,out) if category=='reels' else prepare_image(f,out,category) for f in files]
        for ar in (False,True):
            page=out/(('ar-' if ar else '')+'work-'+slug+'.html'); text=page.read_text(encoding='utf-8'); anchor=f'<div class="{grid}">'; assert text.count(anchor)==1,page
            cards=''.join(reel_card(p,ar) if category=='reels' else image_card(p,ar,category) for p in prepared)
            page.write_text(text.replace(anchor,anchor+cards,1),encoding='utf-8')
        print(f'{category}: {len(files)} new works')
    validate(out)
    print('Validated all public pages and asset references.')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,default=ROOT);p.add_argument('--output',type=Path,default=ROOT/'_site');args=p.parse_args();build(args.source.resolve(), args.output.resolve())
