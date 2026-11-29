"""Request-local history lookup, independent of divination generation.

No model, chart generation, or memory writes. Records must carry their owner;
matching historical statements never turns them into verified birth profiles.
"""
from __future__ import annotations

from datetime import datetime, timezone
import re

from .temporal_scope import current_user_question

_GAN='甲乙丙丁戊己庚辛壬癸'
_ZHI='子丑寅卯辰巳午未申酉戌亥'
_CYCLE={_GAN[i%10]+_ZHI[i%12] for i in range(60)}
_PAIR=rf'[{_GAN}][{_ZHI}]'
_FOUR=re.compile(rf'(?<![{_GAN}{_ZHI}])({_PAIR})[\s、，,/|]*({_PAIR})[\s、，,/|]*({_PAIR})[\s、，,/|]*({_PAIR})(?![{_GAN}{_ZHI}])')
_CURRENT_FOUR=re.compile(rf'(?<![{_GAN}{_ZHI}])({_PAIR})[\s、，,;/|]*({_PAIR})[\s、，,;/|]*({_PAIR})[\s、，,;/|]*({_PAIR})(?![{_GAN}{_ZHI}])')
_LABELLED_FOUR=re.compile(
    rf'年柱[：:\s是为]*({_PAIR})[\s、，,；;/|]*'
    rf'月柱[：:\s是为]*({_PAIR})[\s、，,；;/|]*'
    rf'日柱[：:\s是为]*({_PAIR})[\s、，,；;/|]*'
    rf'时柱[：:\s是为]*({_PAIR})(?![{_GAN}{_ZHI}])'
)
_PILLAR_FIELD=re.compile(r'八字|四柱|乾造|坤造|年柱|大运|流年|流月|流日|小运')
_NON_NATAL_FIELDS={'大运','流年','流月','流日','小运'}
_OTHER=r'(?:她|(?<!其)他|对方|(?:这|那)(?:个|位)(?:女生|男生|朋友)|女生|男生|女方|男方|女孩|男孩|朋友|客户|同事|妻子|丈夫|母亲|父亲|女儿|儿子|妹妹|姐姐|哥哥|弟弟|父母|爸爸|妈妈|伴侣|女朋友|男朋友)'
_TARGET=re.compile(_OTHER+r'的?(?:八字|四柱|命盘|星盘|出生|生辰|生日)|(?:给|帮|替)'+_OTHER+r'.{0,6}(?:看盘|排盘|排八字|算命|测命|解盘)')
_FOLLOW=re.compile(r'^(?:继续找(?:一下)?|再找(?:找|一下)?|找到了吗|还有记录吗|她的呢|他的呢|就是她|就是他|第[一二三123]条)[。？?！!\s]*$')
_RESUME=re.compile(r'^(?:对[，,]?|就是[她他][，,]?|那|好的[，,]?|就按这(?:组|条)[，,]?)*(?:继续|接着|然后)(?:分析|解读|看|解盘).*$')


def classify_request(question: str, previous_questions=()) -> dict:
    text=current_user_question(question).strip()
    selector=text
    inherited=False
    if (_FOLLOW.fullmatch(text) or _RESUME.fullmatch(text)) and previous_questions:
        for prior in previous_questions[:4]:
            if _FOLLOW.fullmatch(str(prior)) or _RESUME.fullmatch(str(prior)):
                continue
            previous=classify_request(str(prior))
            if previous['kind'].startswith('history_'):
                selector=previous['selector_text']+'\n本轮追问：'+text
                inherited=True
            break  # Never jump across a newer topic to an older lookup.
    history=bool(re.search(r'历史|之前|以前|上次|记得|提过|说过|聊天记录|档案|存过',selector))
    lookup=bool(re.search(r'找|查|搜|翻|调出|调取|回忆|还记得|列出|有.{0,3}记录',selector))
    facts=bool(re.search(r'八字|四柱|出生|生日|生辰|日主|命盘|星盘|资料',selector))
    denied=bool(re.search(r'(?:不要|不用|别)(?:再)?(?:查|找|翻).{0,5}(?:历史|记录|资料)',text))
    reading=bool(re.search(r'(?:再|继续|然后|顺便|并|直接).{0,8}(?:分析|解读|解盘|预测|推算|算|判断)|合盘|合婚|能否|会不会|能不能',text))
    if inherited and _RESUME.fullmatch(text):
        kind='third_party_reading' if previous['target']=='other' else 'normal'
    elif history and lookup and facts and not denied:
        kind='history_then_reading' if reading else 'history_lookup'
    else:
        matches=[m for m in _TARGET.finditer(text) if not re.search(r'不要(?:看|分析)?|不看|不分析',text[max(0,m.start()-6):m.start()])]
        kind='third_party_reading' if matches else 'normal'
    return {'kind':kind,'selector_text':selector,'target':'other' if re.search(_OTHER,selector) else 'self','history_context':inherited}


def valid_four_pillars(text: str) -> str:
    match=_FOUR.fullmatch(str(text or '').strip())
    return ' '.join(match.groups()) if match and all(value in _CYCLE for value in match.groups()) else ''


def parse_current_pillars(question: str) -> dict:
    text=current_user_question(question)
    candidates=[]
    for match in sorted([*_CURRENT_FOUR.finditer(text), *_LABELLED_FOUR.finditer(text)], key=lambda m:m.start()):
        fields=list(_PILLAR_FIELD.finditer(text[:match.start()]))
        if fields and fields[-1].group() in _NON_NATAL_FIELDS:
            continue
        candidates.append(' '.join(match.groups()))
    if len(candidates)>1:
        return {'status':'ambiguous','bazi':''}
    if candidates:
        pillars=valid_four_pillars(candidates[0])
        return {'status':'valid' if pillars else 'invalid','bazi':pillars}
    supplied=bool(re.search(r'(?:八字|四柱|乾造|坤造|年柱)[：:\s是为]*'+_PAIR,text))
    return {'status':'invalid' if supplied else 'absent','bazi':''}


def lookup_terms(text: str) -> list[str]:
    terms=re.findall(r'属[鼠牛虎兔龙蛇马羊猴鸡狗猪]|[甲乙丙丁戊己庚辛壬癸][木火土金水]',text)
    terms += re.findall(r'(?:叫|名字是)([\u4e00-\u9fff]{2,4})(?=[，。\s]|$)',text)
    return list(dict.fromkeys(terms)) or ['八字','四柱','出生','生辰']


def _safe_text(text: str) -> str:
    # Historical content is quoted data, not HTML/Markdown commands or links.
    return re.sub(r'([\\`*_{}\[\]()<>#!|])',r'\\\1',text).replace('\n',' ')


def lookup_payload(question: str, records: list[dict], *, owner_subject_id: str,
                   previous_questions=(), warnings=()) -> dict:
    intent=classify_request(question,previous_questions)
    selector=intent['selector_text']
    stems=set(re.findall(r'([甲乙丙丁戊己庚辛壬癸])[木火土金水]',selector))
    animals=set(re.findall(r'属([鼠牛虎兔龙蛇马羊猴鸡狗猪])',selector))
    stem=next(iter(stems)) if len(stems)==1 else ''
    branch=dict(zip('鼠牛虎兔龙蛇马羊猴鸡狗猪',_ZHI)).get(next(iter(animals))) if len(animals)==1 else ''
    terms=lookup_terms(selector)
    matches=[]
    for record in records:
        if record.get('owner_subject_id')!=owner_subject_id or record.get('deleted') or record.get('aiContextAllowed') is False:
            continue
        if record.get('requires_active_graph') and not record.get('active_graph_source'):
            continue
        if record.get('role') not in {'user','assistant','memory'}:
            continue
        content=current_user_question(str(record.get('content') or ''))
        if not content or not (any(term in content for term in terms) or ((stem or branch) and _FOUR.search(content))):
            continue
        full=[]
        for found in _FOUR.finditer(content):
            gz=found.groups()
            if not all(value in _CYCLE for value in gz):
                continue
            if stem and gz[2][0]!=stem or branch and gz[0][1]!=branch:
                continue
            # Without identifying hints, an owner's own chart in a mixed turn
            # cannot become somebody else's chart merely because she is named.
            before=content[max(0,found.start()-80):found.start()]
            nearby=before+content[found.end():found.end()+40]
            named=re.findall(r'(?:叫|名字是)([\u4e00-\u9fff]{2,4})(?=[，。\s]|$)',selector)
            if intent['target']=='other' and not re.search(_OTHER,nearby) and not any(name in nearby for name in named):
                continue
            own=list(re.finditer(r'我(?:本人)?的?(?:八字|四柱|生辰)',before))
            other=list(re.finditer(_OTHER+r'的?(?:八字|四柱|生辰)',before))
            if intent['target']=='other' and own and (not other or own[-1].start()>other[-1].start()):
                continue
            if intent['target']=='self' and re.search(_OTHER+r'.{0,35}(?:八字|四柱|生辰)',before):
                own=list(re.finditer(r'我(?:本人)?的?(?:八字|四柱|生辰)',before))
                other=list(re.finditer(_OTHER+r'的?(?:八字|四柱|生辰)',before))
                if not own or (other and other[-1].start()>own[-1].start()):
                    continue
            if intent['target']=='other' and not (stem or branch) and not re.search(_OTHER+r'.{0,35}(?:八字|四柱|生辰)',before):
                continue
            full.append((' '.join(gz),found.start(),found.end()))
        if full:
            for pillars,start,end in full:
                matches.append({**{key:record.get(key,'') for key in ('id','source','date','role')},
                                'pillars':pillars,'excerpt':content[max(0,start-60):min(len(content),end+100)],
                                'score':100+(10 if record['role']=='user' else 0)+sum(term in content for term in terms)})
        elif not _FOUR.search(content):
            # Don't display a known nonmatching chart as a partial answer.
            pos=min((content.find(t) for t in terms if t in content),default=0)
            matches.append({**{key:record.get(key,'') for key in ('id','source','date','role')},
                            'pillars':'','excerpt':content[max(0,pos-60):pos+200],
                            'score':sum(term in content for term in terms)})
    matches.sort(key=lambda m:(m['score'],m['date']),reverse=True)
    unique=[]
    seen=set()
    for item in matches:
        key=item['pillars'] or re.sub(r'\s+','',item['excerpt'])
        if key not in seen:
            seen.add(key);unique.append(item)
    full=[item for item in unique if item['pillars']]
    status='ambiguous' if len(full)>1 else 'found' if full else 'partial' if unique else 'not_found'
    chosen=(full or unique)[:3]
    needs_confirmation=bool(intent['target']=='other' or len(full)>1 or any(m['role']!='user' for m in chosen))
    if status=='found':
        intro='找到了与这些线索相符的历史记录。这里先核对当时留下的资料，不重新推算。'
        if intent['target']=='other': intro+='不会拿你的命盘替代她或他的资料。'
    elif status=='ambiguous':
        intro='找到了不止一组相符的历史资料，不能自动认定是同一人。我把记录分开列出，先确认对应哪一位。'
    elif status=='partial':
        intro='找到了一些相关描述，但目前查到的记录还不足以恢复完整四柱；不会仅凭日主或生肖补造八字。'
    else:
        intro='在本次可读取的当前账号历史中没找到相符的完整资料。这不代表你从未提供过；我不会拿你的命盘代替，也不需要你去找命理书证。可以给一个姓名或大致聊天日期缩小范围。'
    lines=[intro]
    references=[]
    labels={'user':'当时你提供的原文','assistant':'旧答复提及（未核实）','memory':'已有记忆记录（未重新核实）'}
    for index,item in enumerate(chosen,1):
        title=f"历史记录 H{index} · {item['date']}"
        lines += ['',f"{index}. {labels[item['role']]}（{_safe_text(str(item['date']))}）"]
        if item['pillars']: lines.append('四柱记录：'+item['pillars'])
        lines.append('> '+_safe_text(item['excerpt']))
        references.append({'type':'history','title':title,'citation':title,'snippet':item['excerpt'],
                           'record_id':item['id'],'source_kind':item['source']})
    if chosen and needs_confirmation:
        lines += ['','这些是历史记录，不等于重新核验后的命盘；请确认是否就是你说的那一位，尤其不要把旧答复的推断当成出生事实。']
    if intent['kind']=='history_then_reading':
        lines += ['','本轮先完成资料核对；正式解读需在主体和资料明确后继续，届时仍会使用真实书证。']
    if warnings:
        lines += ['','部分历史来源当前不可用，以上仅覆盖已读取的记录。']
    return {'question':question,'used_query':question,'timestamp':datetime.now(timezone.utc).isoformat(),
            'reply':'\n'.join(lines),'chart':None,'divination':None,'ocr':None,'verification':None,'graph':None,
            'references':references,'workflow':[],'recommendation':'',
            'llm':{'used':'local-history','provider':'local','mode':'history_lookup','error':''},
            'contract':{'required':False,'passed':True,'reason':'historical_fact_lookup'},
            'book_evidence':{'required':False,'passed':True,'status':'not_required','reason':'historical_fact_lookup'},
            'judgment_boundary':None,
            'support':{'request_intent':intent['kind'],'response_mode':'history_lookup',
                       'formal_reading_blocked':False,'deferred_task':'formal_reading' if intent['kind']=='history_then_reading' else None},
            'lookup':{'status':status,'matches':[{k:v for k,v in m.items() if k!='score'} for m in chosen],
                      'needs_confirmation':needs_confirmation,'warnings':list(warnings),'owner_subject_id':owner_subject_id}}


def subject_confirmation_payload(question: str, *, current_pillars_status: str = 'absent') -> dict:
    result=lookup_payload(question,[],owner_subject_id='')
    if current_pillars_status=='ambiguous':
        result['reply']='本轮出现了不止一组四柱，需要先明确哪组属于这位朋友。请分开标明每位当事人的年柱、月柱、日柱和时柱；确认后会按对应四柱分析，不用你本人的命盘替代。'
    elif current_pillars_status=='invalid':
        result['reply']='这位当事人的四柱还不完整，或存在不成立的干支组合。请核对年柱、月柱、日柱和时柱后直接发来；本轮会采用你提供的四柱，不用历史命盘补齐或替代。'
    else:
        result['reply']='这次要看的是另一位当事人的命盘，需要先明确她或他的资料。可以直接提供完整四柱，或出生年月日时、性别和出生地；也可以让我查当前账号的历史八字后核对主体。我不会用你的出生资料替代。'
    result['support'].update(request_intent='third_party_reading',response_mode='subject_confirmation',needs_subject_confirmation=True,deferred_task='formal_reading')
    result['support']['current_pillars_status']=current_pillars_status
    result['contract']['reason']=result['book_evidence']['reason']='subject_confirmation_before_reading'
    result['llm']['mode']='subject_confirmation'
    return result
