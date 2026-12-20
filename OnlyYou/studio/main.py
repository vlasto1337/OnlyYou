"""OnlyYou. Local project manager and KIE bridge. Python 3.10+."""
from __future__ import annotations
import argparse, datetime, hashlib, html, json, math, os, re, shutil, subprocess, sys
from pathlib import Path
import runtime

ROOT = Path(__file__).resolve().parents[1]
STUDIO, INBOX, CAST, REELS, READY = [ROOT / s for s in
    ('00_Studio','01_Inbox','02_Cast','03_Reels','04_Ready')]

def check(condition, message):
    if not condition:
        raise ValueError(message)

def save(p, data):
    tmp = p.with_suffix(p.suffix + f'.{os.getpid()}.tmp')
    if not isinstance(data,str):
        data = json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)
    tmp.write_text(data.rstrip()+'\n', encoding='utf-8')
    tmp.replace(p)

def read(p):
    return p.read_text(encoding='utf-8-sig').strip()

def load(p):
    return json.loads(read(p))

def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for buf in iter(lambda: f.read(1024*1024),b''):
            h.update(buf)
    return h.hexdigest()

def clean(s, length=80):
    s = ' '.join(s.split())
    check(0 < len(s) <= length and '|' not in s and not re.search(r'(?i)bearer\s|https?://|[a-z0-9_-]{32,}',s),'Проверьте текст, длину и отсутствие секретов.')
    return s

def safe(base, name, pattern):
    check(re.fullmatch(pattern, name), 'Проверьте код папки.')
    d = base/name
    check(d.is_dir() and d.resolve().parent==base.resolve() and not d.is_symlink(),'Папка не найдена или является ссылкой.')
    return d

def new(base, prefix, width=2):
    for i in range(1,10000):
        d = base/(prefix+str(i).zfill(width))
        try:
            d.mkdir()
            return d
        except FileExistsError:
            pass
    raise RuntimeError('Исчерпана нумерация.')

def log(folder,msg):
    stamp = datetime.datetime.now().astimezone().isoformat(timespec='seconds')
    with (folder/'HISTORY.md').open('a', encoding='utf-8') as f:
        f.write(f'- {stamp} · {msg}\n')

def person(s):
    return safe(CAST,s,r'P\d{2,4}')

def version(s):
    check(re.fullmatch(r'P\d{2,4}/v\d{2,4}',s),'Образ записывается как P01/v01.')
    p,v=s.split('/')
    return safe(person(p),v,r'v\d{2,4}')

def reel(s):
    return safe(REELS,s,r'R\d{3,4}')

def listing():
    looks=[]
    for p in sorted(CAST.glob('P*/v*/look.json')):
        rec=load(p)
        loc=p.parent.relative_to(CAST).as_posix()
        looks.append([loc,rec['person'],rec['name'],'утверждён' if (p.parent/'lock.json').exists() else 'черновик'])
    return looks

def index():
    lines=['# Каталог студии','','Обновляется командой list. Описания и решения хранятся в отдельных папках.','','## Персонажи и версии','']
    for code,who,title,status in listing():
        lines.append(f'- [{code}](../02_Cast/{code}/LOOK.md) · {who} / {title} · {status}')
    if not listing():
        lines.append('Пока нет персонажей.')
    lines+=['','## Ролики','']
    for p in sorted(REELS.glob('R*/reel.json')):
        data=load(p)
        code=p.parent.name
        lines.append(f"- [{code}](../03_Reels/{code}/BRIEF.md) · {data['name']} · {data['look']} · {data['state']}")
    if lines[-1]=='':
        lines.append('Пока нет роликов.')
    save(STUDIO/'INDEX.md','\n'.join(lines))
    return '\n'.join(lines)

def choose(code):
    if not code:
        approved=[r[0] for r in listing() if r[-1]=='утверждён']
        check(len(approved)==1,'Назовите один утверждённый образ. Выбор неоднозначен или нет утверждённых версий. См. list.')
        code=approved[0]
    v=version(code)
    check((v/'lock.json').exists(),'Образ ещё не утверждён.')
    check(fingerprint(v)==load(v/'lock.json'),'Изменена утверждённая версия. Восстановите копию или согласуйте новую версию.')
    return code,v

def fingerprint(v):
    rec=load(v/'look.json')
    return {f:sha(v/f) for f in ['LOOK.md','look.json']+[r['file'] for r in rec['images']]}

def make_look(a):
    title=clean(a.name)
    if a.person:
        p=person(a.person)
        who=read(p/'NAME.txt')
    else:
        who=clean(a.new)
        p=new(CAST,'P')
        save(p/'NAME.txt',who)
        save(p/'PERSON.md',f'# {who} · {p.name}\n\n## Что объединяет версии\n\n## Что согласовано для работы с изображением\n\n## Предпочтения и ограничения\n')
    v=new(p,'v')
    (v/'refs').mkdir()
    (v/'review').mkdir()
    code=f'{p.name}/{v.name}'
    save(v/'look.json',{'person':who,'name':title,'images':[]})
    save(v/'LOOK.md',f"""# {who} / {title} · {code}

## Лицо
Анфас, оба поворота, профиль, брови, глаза, нос, губы, линия челюсти, асимметрия.

## Мимика и движение
Нейтральное выражение, улыбка, взгляд, поворот головы.

## Волосы и кожа
Корни, оттенок при дневном свете, длина, пробор, текстура, тон и видимые детали.

## Пропорции
Силуэт спереди и сбоку, плечи, талия, бёдра, осанка. Укажите искажения объектива.

## Какую ретушь сохранить
Отделите постоянные признаки от макияжа, одежды и освещения сцены.

## Карта кадров
Для каждого номера укажите его роль, достоверность и ограничения. Отметьте исходные фото и синтетические пробы отдельно.

## Для модели
[Заполнить] Короткая согласованная характеристика на английском с опорой на фото, без имени и других персональных данных.
""")
    log(v,'Создан черновик.')
    return code

def picture(src, dst):
    # Decode just the first frame, respect orientation and strip camera metadata.
    ff,_=runtime.ffpaths()
    check(src.is_file() and src.suffix.lower() in {'.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff','.heic','.heif','.avif'},'Нужен файл изображения.')
    cmd=[ff,'-v','error','-nostdin','-n','-protocol_whitelist','file','-i',str(src.resolve()),'-map_metadata','-1','-frames:v','1',
         '-vf',r"scale=w=min(2600\,iw):h=min(2600\,ih):force_original_aspect_ratio=decrease,setsar=1",
         '-pix_fmt','rgb24',str(dst)]
    r=subprocess.run(cmd,capture_output=True,env={k:v for k,v in os.environ.items() if k.upper() not in ('KIE_API_KEY','FFREPORT')})
    check(not r.returncode and dst.exists(),'Не удалось прочитать фото. Попробуйте сохранить в JPEG или PNG.')
    with dst.open('rb') as im:
        im.seek(16)
        w,h=[int.from_bytes(im.read(4),'big') for _ in range(2)]
    check(min(w,h)>=240 and max(w,h)<=8*min(w,h) and dst.stat().st_size<30_000_000,'Нужно фото от 240 пикселей по короткой стороне, пропорции до 8:1, PNG до 30 МБ.')

def add_photo(a):
    v=version(a.code) if a.action=='photo' else reel(a.code)
    check(not (v/'lock.json').exists(),'Создайте новую версию образа.')
    recfile=v/('look.json' if a.action=='photo' else 'reel.json')
    rec=load(recfile)
    role=clean(a.role,200)
    group='refs' if a.action=='photo' else 'style'
    idx=len(rec['images'])+1
    name=f'{group}/{idx:02d}.png'
    staging=v/group/f'pending-{os.getpid()}.png'
    try:
        picture(a.file,staging)
        digest=sha(staging)
        check(all(r['sha256']!=digest for r in rec['images']),'Это фото уже добавлено.')
        check(not (v/name).exists(),'Номер занят. Проверьте папку.')
        staging.rename(v/name)
    finally:
        staging.unlink(missing_ok=True)
    rec['images'].append(dict(file=name,role=role,sha256=digest))
    save(recfile,rec)
    cards=''.join(f'<figure><img src="{r["file"]}"><figcaption>{i:02} · {html.escape(r["role"])}</figcaption></figure>' for i,r in enumerate(rec['images'],1))
    save(v/'Gallery.html','<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>OnlyYou</title><style>body{background:#201c25;color:#faf3e9;font:17px system-ui;margin:4%}main{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:16px}figure{margin:0}img{width:100%;height:380px;object-fit:contain;background:#151419}figcaption{padding:10px 0}</style><h1>'+html.escape(rec['name'])+'</h1><main>'+cards+'</main>')
    log(v,'Добавлено фото '+str(idx))
    return name

def approve(a):
    v=version(a.code)
    check(not (v/'lock.json').exists(),'Версия уже зафиксирована.')
    check(a.confirm and load(v/'look.json')['images'] and '[Заполнить]' not in read(v/'LOOK.md'),'Нужны фото, заполненная карточка и явное подтверждение.')
    save(v/'lock.json',fingerprint(v))
    log(v,'Образ согласован. Для правок создайте следующую версию.')
    return a.code

def make_project(a):
    code,v=choose(a.look)
    title,target=clean(a.name),clean(a.target,300)
    src=a.file.resolve()
    check(src.is_file() and src.suffix.lower() in {'.mp4','.mov'},'Выберите MP4 или MOV.')
    import media
    info=media.probe(src)
    r=new(REELS,'R',3)
    for folder in ('source','style','work','takes','qa','exports'):
        (r/folder).mkdir()
    filename='source/original'+src.suffix.lower()
    shutil.copyfile(src,r/filename)
    rec=dict(name=title,look=code,target=target,images=[],source=filename,sha256=sha(r/filename),state='задание',lock=sha(v/'lock.json'))
    save(r/'reel.json',rec)
    save(r/'BRIEF.md',f"""# {r.name} · {title}

Образ {code}. Кого заменить — {target}.

## Меняем
Только указанного человека по согласованному образу.

## Сохраняем
Исходный звук целиком, длительность, ракурс, жесты, одежду, фон, других людей, монтаж, титры и их время.

## Сложные кадры и номера
Отметить перекрытия, начало и конец надписей, движение, склейки.

## Разрешение отправить материалы и бюджет
Отметить решение перед платным запуском. Без ключей и личных ссылок.

## Итог и правки
Указать выбранный дубль, отклонения и исправления.
""")
    save(r/'DIRECTION.txt','[Заполнить] Describe the exact target in English, shot by shot, including first and last frame, gestures, occlusions, unmodified details and explicitly requested exceptions. No private names.')
    log(r,'Создан проект для '+code)
    return dict(reel=r.name,look=code,source=info)

def state(r,msg):
    rec=load(r/'reel.json')
    rec['state']=msg
    save(r/'reel.json',rec)
    log(r,msg)

def original(r):
    rec=load(r/'reel.json')
    src=r/rec['source']
    check(src.parent==r/'source' and src.resolve().parent==r/'source' and sha(src)==rec['sha256'],'Исходный файл изменён.')
    return src

def prepare(r):
    import media
    if (r/'work/media.json').is_file():
        check(load(r/'work/media.json')['source_sha256']==sha(original(r)) and (r/'work/scene.mp4').is_file(),'Проверьте рабочую копию.')
        return load(r/'work/media.json')
    result=media.prepare(original(r),r/'work')
    state(r,'подготовлен')
    return result

def plan(a,r):
    import kie,media
    rec=load(r/'reel.json')
    code,v=choose(rec['look'])
    check(sha(v/'lock.json')==rec['lock'],'Выбрана другая версия. Создайте новый проект.')
    photos=load(v/'look.json')['images']
    picks=a.refs or list(range(1,min(6,len(photos))+1))
    check(len(set(picks))==len(picks) and all(0<i<=len(photos) for i in picks),'Проверьте номера фото.')
    notes=read(v/'LOOK.md').split('## Для модели')[-1].strip()
    direction=read(r/'DIRECTION.txt')
    check('## Для модели' in read(v/'LOOK.md') and notes and direction and '[Заполнить]' not in notes+direction,'Заполните LOOK.md и DIRECTION.txt.')
    meta=prepare(r)
    scene=r/'work/scene.mp4'
    if a.plate:
        scene=safe_file(r/'work',a.plate,r'[A-Za-z0-9_-]+\.mp4')
    info=media.probe(scene)
    check(not info['has_audio'] and all(meta['scene'][k]==info[k] for k in ('frames','width','height','fps_ratio')),'Требуется немая копия с точным числом кадров, частотой и размерами scene.mp4.')
    check(scene.stat().st_size<=100000000,'Рабочее видео превышает 100 МБ.')
    files=[(v,p,'identity') for p in (photos[i-1] for i in picks)]
    if not a.no_style:
        files += [(r,p,'wardrobe or prop ONLY, ignore model and background') for p in rec['images']]
    check(1<=len(files)<=50,'Нужно от 1 до 50 референсов.')
    paths=[]
    roles=[]
    for i,(base,p,kind) in enumerate(files,1):
        path=base/p['file']
        check(path.resolve().is_relative_to(base.resolve()) and path.parent==base/('refs' if base==v else 'style') and sha(path)==p['sha256'],'Изменился референс.')
        paths.append(path)
        roles.append(f"Image{i} ({kind}): {p['role']}")
    prompt='\n'.join([
       'Edit Video1 in place, frame by frame. Replace only the designated performer with the same person consistently across the shot. Use this ordered reference map:',
       *roles, 'Identity notes: '+notes,'Scene direction: '+direction,
       'Preserve every original cut and camera movement, lens, natural grain, background, lighting, reflections, props, other people, text, clothing and framing except the explicit changes above. Match start and end poses, motion timing, gaze, blink, expression, mouth motion, hand contacts, occlusions and hair movement exactly. Maintain realistic skin texture and consistent body proportions, natural shadows and motion blur. No beauty filter, added titles, logos, invented gestures, reframing or stylization.'])
    check(len(prompt)<=20000 and not re.search(r'(?i)bearer\s|https?://|[a-f0-9]{32,}|[A-Z]:[\\/]',prompt),'Уберите секреты, пути и ссылки. Лимит задания 20 000 символов.')
    sec=info['duration']
    data={'look':code,'seconds':sec,'estimate':kie.estimate(sec),'roles':roles,'video':scene.relative_to(r).as_posix(),'refs':[p.relative_to(ROOT).as_posix() for p in paths],'digest':[sha(p) for p in [scene]+paths],'prompt':prompt}
    d=new(r/'takes','T')
    save(d/'plan.json',data)
    save(d/'PROMPT.txt',prompt)
    state(r,f'{d.name} · расчёт')
    return dict(take=d.name,seconds=sec,estimate=data['estimate'],roles=roles,warnings=meta.get('warnings',[]))

def safe_file(base,name,pattern):
    check(re.fullmatch(pattern,name),'Проверьте имя файла.')
    p=base/name
    check(p.is_file() and p.resolve().parent==base.resolve() and not p.is_symlink(),'Файл отсутствует или является ссылкой.')
    return p

def send(a,r,d):
    import kie,media
    check(a.confirm and math.isfinite(a.limit),'Нужно разрешение на отправку и расчётный лимит.')
    q=load(d/'plan.json')
    code,v=choose(q['look'])
    rec=load(r/'reel.json')
    check(rec['look']==code and rec['lock']==sha(v/'lock.json'),'Образ изменён.')
    original(r)
    scene=r/q['video']
    pics=[ROOT/name for name in q['refs']]
    allowed={(v/p['file']).resolve() for p in load(v/'look.json')['images']}|{(r/p['file']).resolve() for p in rec['images']}
    check(scene.resolve().parent==r/'work' and all(p.resolve() in allowed and p.resolve().parent in {v/'refs',r/'style'} for p in pics),'Задание содержит посторонние файлы.')
    check(q['digest']==[sha(p) for p in [scene]+pics] and read(d/'PROMPT.txt')==q['prompt'],'После расчёта изменились файлы. Нужен новый plan.')
    info=media.probe(scene)
    check(not info['has_audio'] and info['duration']==q['seconds'],'Изменилась длительность или появился звук.')
    check(kie.estimate(q['seconds'])==q['estimate']<=a.limit,'Оценка изменилась или превышает разрешённый лимит.')
    result=kie.submit(runtime.get_key(),d,scene,pics,q['prompt'],a.limit,q['seconds'])
    state(r,d.name+' · '+result['state'])
    return result

def review(r,src,out):
    import media
    n=media.probe(src)['frames']
    ids=sorted({round((n-1)*f/5) for f in range(6)})
    select='+'.join(f'eq(n\\,{i})' for i in ids)
    vf=f"select={select},scale=220:320:force_original_aspect_ratio=decrease,pad=220:320:(ow-iw)/2:(oh-ih)/2,setsar=1,tile={len(ids)}x1:padding=2"
    filters=f"[0:v]{vf}[a];[1:v]{vf}[b];[a][b]vstack=inputs=2"
    target=r/'qa'/(out.stem+'.jpg')
    result=subprocess.run([runtime.ffpaths()[0],'-v','error','-nostdin','-y','-i',str(src),'-i',str(out),'-filter_complex',filters,'-frames:v','1','-q:v','2',str(target)],capture_output=True,env={k:v for k,v in os.environ.items() if k.upper() not in ('KIE_API_KEY','FFREPORT')})
    return target.name if result.returncode==0 and target.is_file() else 'Соберите сравнение вручную.'

def finish(a,r,d):
    import media
    src=original(r)
    inp=safe_file(d,a.picture,r'[a-zA-Z0-9_-]+\.mp4')
    name=d.name+'_'+a.version
    check(re.fullmatch(r'T\d{2,4}_v\d{2,4}',name),'Укажите версию v01, v02 и т. д.')
    out=r/'exports'/(name+'.mp4')
    check(not out.exists(),'Выберите новую версию. Файл уже есть.')
    data=media.finish(src,inp,r/'work',out)
    state(r,name+' · на просмотре')
    return dict(output=out.name,report=data['report'],audio=data['audio_verified'],timing=data['timing_verified'],warnings=data['warnings'],comparison=review(r,src,out))

def release(a,r):
    check(a.reviewed,'Сначала нужна визуальная проверка.')
    out=safe_file(r/'exports',a.file,r'T\d{2,4}_v\d{2,4}\.mp4')
    report=load(r/'work'/(out.stem+'.verification.json'))
    check(sha(original(r))==load(r/'work/media.json')['source_sha256'] and report['output_sha256']==sha(out) and report['timing_verified'] and (report['audio_verified'] is True or (report['audio_verified'] is None and not report['output']['has_audio'])),'Проверка экспорта не пройдена.')
    target=READY/(r.name+'_'+out.name)
    check(not target.exists(),'Файл уже выдан.')
    with target.open('xb') as f, out.open('rb') as g:
        shutil.copyfileobj(g,f)
    check(sha(target)==sha(out),'Проверьте свободное место.')
    state(r,target.name+' · готов')
    return target.relative_to(ROOT).as_posix()

def policy(mode=None):
    p=STUDIO/'POLICY.md'
    if mode is not None:
        check(mode in ('ask','never'),'Используйте ask или never.')
        save(p,'# Настройка расходов владельца\n\nMode = '+mode+'\n\n'+(
            'Для нового плана дороже 250 кредитов запросить подтверждение до первого запуска.'
            if mode=='ask' else 'По выбору владельца повторно не спрашивать про стоимость. Всегда показывать оценку и доступный баланс.'))
    m='never' if p.is_file() and 'Mode = never' in read(p).splitlines() else 'ask'
    return {'mode':m, 'threshold':250, 'unit':'KIE credits'}

def intake(title=None):
    pref=STUDIO/'inbox.json'
    if not title:
        title=load(pref)['folder'] if pref.is_file() else 'Персонаж 1'
    name=clean(title,64)
    check(not re.search(r'[<>:"/\\|?*\x00-\x1f]',name) and not name.endswith('.') and
          not re.match(r'(?i)^(con|nul|prn|aux|com[0-9]|lpt[0-9])(\.|$)',name),
          'Выберите простое имя папки без знаков пути.')
    dest=INBOX/name
    check(INBOX.resolve().parent==ROOT and dest.resolve().parent==INBOX and not dest.is_symlink(),
          'Нужна обычная папка внутри 01_Inbox.')
    dest.mkdir(exist_ok=True)
    if not pref.exists() or load(pref)['folder']!=name:
        save(pref,{'folder':name})
    return str(dest.resolve())

def run(a):
    op=a.action
    if op=='policy': return policy(a.mode)
    if op=='folder': return {'inbox':intake(a.name)}
    if op=='init':
        for d in (STUDIO,INBOX,CAST,REELS,READY):
            d.mkdir(exist_ok=True)
        ff='OK'
        try:
            for exe in runtime.ffpaths():
                subprocess.run([exe,'-version'],capture_output=True,check=True,env={k:v for k,v in os.environ.items() if k.upper() not in ('KIE_API_KEY','FFREPORT')})
        except (RuntimeError,subprocess.SubprocessError,OSError):
            ff='См. modules/SETUP.md'
        if not (STUDIO/'INDEX.md').exists():
            index()
        return dict(python=sys.version.split()[0],ffmpeg=ff,inbox=intake(a.name),approved=[x[:3] for x in listing() if x[-1]=='утверждён'],network='off')
    if op=='list': return index()
    if op=='balance':
        import kie
        return dict(credits=kie.balance(runtime.get_key()))
    if op=='look': return make_look(a)
    if op in ('photo','style'): return add_photo(a)
    if op=='approve': return approve(a)
    if op=='reel': return make_project(a)
    r=reel(a.code)
    if op=='prepare': return prepare(r)
    if op=='plan': return plan(a,r)
    if op=='release': return release(a,r)
    d=safe(r/'takes',a.take,r'T\d{2,4}')
    if op=='submit': return send(a,r,d)
    if op=='fetch':
        import kie
        if (d/'result.mp4').is_file(): return kie.fetch('',d,wait=a.wait)
        result=kie.fetch(runtime.get_key(),d,wait=a.wait)
        state(r,d.name+' · '+result['state'])
        return result
    if op=='finish': return finish(a,r,d)

def parser():
    cli=argparse.ArgumentParser(description='OnlyYou · управление локальным проектом')
    subs=cli.add_subparsers(dest='action',required=True)
    for name in ['list','balance']: subs.add_parser(name)
    for name in ['init','folder']: subs.add_parser(name).add_argument('--name')
    subs.add_parser('policy').add_argument('mode',nargs='?',choices=['ask','never'])
    p=subs.add_parser('look')
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument('--new')
    g.add_argument('--person')
    p.add_argument('--name',required=True)
    p=subs.add_parser('reel')
    p.add_argument('file',type=Path)
    p.add_argument('--name',required=True)
    p.add_argument('--look')
    p.add_argument('--target',required=True)
    for name in ['photo','style','approve','prepare','plan','submit','fetch','finish','release']:
        p=subs.add_parser(name)
        p.add_argument('code')
        if name in ('photo','style'):
            p.add_argument('file',type=Path)
            p.add_argument('--role',required=True)
        if name=='plan':
            p.add_argument('--refs',nargs='+',type=int)
            p.add_argument('--no-style',action='store_true')
            p.add_argument('--plate')
        if name in ('approve','submit'): p.add_argument('--confirm',action='store_true')
        if name in ('submit','fetch','finish'): p.add_argument('take')
        if name=='submit': p.add_argument('--limit',type=float,required=True)
        if name=='fetch': p.add_argument('--wait',type=float,default=0)
        if name=='finish':
            p.add_argument('--picture',default='result.mp4')
            p.add_argument('--version',default='v01')
        if name=='release':
            p.add_argument('file')
            p.add_argument('--reviewed',action='store_true')
    return cli

if __name__=='__main__':
    args=parser().parse_args()
    try:
        answer=run(args)
        if args.action not in ('init','list','balance','policy','folder'): index()
        print(answer if isinstance(answer,str) else json.dumps(answer,indent=2,ensure_ascii=False))
    except (RuntimeError,ValueError,OSError,KeyError,IndexError) as err:
        msg=str(err) if isinstance(err,(RuntimeError,ValueError)) else 'Не удалось обработать файл или запись. Проверьте проект и доступ.'
        print('OnlyYou · '+msg,file=sys.stderr)
        sys.exit(1)
