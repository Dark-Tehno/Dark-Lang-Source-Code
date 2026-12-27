# Copyright 2026 Dark.Tehno
# Licensed under the Apache License, Version 2.0
"""Модуль docs: docs.create("main.dark" или "папка", "docs.html")."""
import json
import os

from dark_code.lexer import lex
from dark_code.parser import Parser

__all__ = ['native_docs_create']

CASTS = {'to_str': 'str', 'to_int': 'int', 'to_float': 'float', 'type': 'str'}
LITERALS = {'none': 'none', 'num': 'int', 'float': 'float', 'str': 'str', 'bool': 'bool',
            'list': 'list', 'dict': 'dict', 'input': 'str', 'enumerate': 'list'}


def parse(src):
    p = Parser(lex(src))
    return p.parse()[1], p.errors


def walk(node):
    """Все узлы AST, включая выражения внутри `шаблонных {строк}`. Вложенные def пропускаются."""
    if isinstance(node, list):
        for n in node:
            yield from walk(n)
    elif isinstance(node, tuple) and node:
        if node[0] in ('func_def', 'class_def'):
            return
        yield node
        if node[0] == 'str' and len(node) == 4 and node[2] == '`':
            text = node[1].replace('{{', '').replace('}}', '')
            for part in text.split('{')[1:]:
                try:
                    for st in parse(part.split('}')[0])[0]:
                        yield from walk(st)
                except Exception:
                    pass
        for child in node:
            if isinstance(child, (tuple, list)):
                yield from walk(child)


def show(n):
    """AST выражения обратно в текст."""
    t = n[0]
    if t in ('num', 'float', 'var'):
        return str(n[1])
    if t == 'none':
        return 'none'
    if t == 'bool':
        return 'true' if n[1] else 'false'
    if t == 'str':
        q = n[2]
        return q + n[1].replace('\n', '\\n') + q
    if t == 'binop' or t == 'logical_op':
        return f'{show(n[2])} {n[1]} {show(n[3])}'
    if t == 'unary':
        return ('not ' if n[1] == 'not' else n[1]) + show(n[2])
    if t == 'func_call':
        return f"{show(n[1])}({', '.join(map(show, n[2]))})"
    if t == 'member_access':
        return f'{show(n[1])}.{n[2]}'
    if t == 'index_access':
        return f'{show(n[1])}[{show(n[2])}]'
    if t == 'list':
        return '[' + ', '.join(map(show, n[1])) + ']'
    if t == 'dict':
        return '{' + ', '.join(f'{show(k)}: {show(v)}' for k, v in n[1]) + '}'
    if t == 'input':
        return 'input()'
    return f'{t}({show(n[1])})'


def block_ends(src):
    """{строка начала function/class: строка её end}."""
    stack, ends, prev = [], {}, None
    for tok in lex(src):
        if prev != 'DOT':
            if tok.type in ('WHILE', 'FOR', 'TRY', 'FUNCTION', 'CLASS') or (tok.type == 'IF' and prev != 'ELSE'):
                stack.append((tok.type, tok.line))
            elif tok.type == 'END' and stack:
                kind, start = stack.pop()
                if kind in ('FUNCTION', 'CLASS'):
                    ends[start] = tok.line
        prev = tok.type
    return ends


def comment_above(lines, line):
    out, i = [], line - 2
    while i >= 0 and lines[i].strip().startswith('#'):
        out.insert(0, lines[i].strip().lstrip('# '))
        i -= 1
    return ' '.join(out)


def load_project(path):
    """Читает файл и всё, что он подключает через use/from, либо все .dark в папке."""
    path = os.path.abspath(path)
    if os.path.isdir(path):
        root = path
        queue = sorted(os.path.join(d, f) for d, _, fs in os.walk(path) for f in fs if f.endswith('.dark'))
    elif os.path.isfile(path):
        root, queue = os.path.dirname(path), [path]
    else:
        raise TypeError(f"docs.create(): не найдено '{path}'")
    files = {}
    while queue:
        full = queue.pop(0)
        key = os.path.relpath(full, root).replace(os.sep, '/')
        if key in files:
            continue
        with open(full, encoding='utf-8-sig') as f:
            src = f.read()
        ast, errors = parse(src)
        f = files[key] = {'src': src, 'ast': ast, 'imports': {}, 'names': {},
                          'errors': [f'строка {e.line}: {e.message}' for e in errors]}
        for st in walk(ast):
            if st[0] in ('import', 'from_import'):
                name = st[1][0]
                target = os.path.join(os.path.dirname(full), name + '.dark')
                dep = None
                if os.path.isfile(target):
                    queue.append(target)
                    dep = os.path.relpath(target, root).replace(os.sep, '/')
                f['imports'][name] = dep
                if st[0] == 'from_import' and dep:
                    f['names'].update({n: dep for n in st[2]})
    return files


def analyze(files):
    units, classes = {}, {}

    def add(file, name, params, body, line, cls=None):
        f = files[file]
        lines = f['src'].split('\n')
        uid = f'{file}::{name}'
        doc = comment_above(lines, line) if line else ''
        if not doc and body and body[0][0] == 'expr' and body[0][1][0] == 'str':
            doc = body[0][1][1]
        units[uid] = {'id': uid, 'file': file, 'name': name, 'cls': cls, 'line': line or 1,
                      'end': block_ends(f['src']).get(line, len(lines)) if line else len(lines),
                      'doc': doc, 'params': [{'name': p, 'types': set(), 'values': []} for p in params],
                      'returns': [], 'calls': [], 'io': set(), 'body': body}
        for st in body:
            nested(file, st, '' if line == 0 else name + '.')

    def nested(file, st, prefix):
        if st[0] == 'func_def':
            add(file, prefix + st[1], st[2], st[3], st[4])
        elif st[0] == 'class_def':
            classes[st[1]] = {'base': st[2], 'file': file}
            for m in st[3]:
                add(file, f'{st[1]}.{m[1]}', m[2], m[3], m[4], st[1])

    for file, f in files.items():
        add(file, '(запуск файла)', [], f['ast'], 0)

    def method(cls, name):
        seen = set()
        while cls in classes and cls not in seen:
            seen.add(cls)
            uid = f"{classes[cls]['file']}::{cls}.{name}"
            if uid in units:
                return uid
            cls = classes[cls]['base']
        return None

    def types_of(e, env):
        t = e[0]
        if t in LITERALS:
            return {LITERALS[t]}
        if t in CASTS:
            return {CASTS[t]}
        if t == 'var':
            return env.get(e[1], set())
        if t == 'func_call' and e[1][0] == 'var' and e[1][1] in classes:
            return {e[1][1]}
        if t == 'binop':
            if e[1] in ('==', '!=', '<>', '<', '>', '<=', '>='):
                return {'bool'}
            both = types_of(e[2], env) | types_of(e[3], env)
            return {'str'} if 'str' in both else both
        return set()

    def targets(u, callee, env):
        """[(id, точно ли)] для вызываемого выражения."""
        file = u['file']
        if callee[0] == 'var':
            name = callee[1]
            if name in classes:
                uid = method(name, '__main__')
                return [(uid, True)] if uid else []
            for uid in (f"{u['id']}.{name}",
                        f'{file}::{name}', f"{files[file]['names'].get(name)}::{name}"):
                if uid in units:
                    return [(uid, True)]
        elif callee[0] == 'member_access':
            obj, name = callee[1], callee[2]
            if obj[0] == 'var':
                dep = files[file]['imports'].get(obj[1])
                if dep:
                    uid = f'{dep}::{name}'
                    if name in classes:
                        uid = method(name, '__main__')
                    return [(uid, True)] if uid in units else []
                if obj[1] in files[file]['imports']:
                    return []
                if u['cls'] and u['params'] and obj[1] == u['params'][0]['name']:
                    uid = method(u['cls'], name)
                    return [(uid, True)] if uid else []
            known = [method(c, name) for c in types_of(obj, env) if c in classes]
            if any(known):
                return [(k, True) for k in known if k]
            return [(x['id'], False) for x in units.values() if x['cls'] and x['name'].endswith('.' + name)]
        return []

    # Первый параметр метода всегда объект: свой класс или наследник, не переопределивший метод
    for u in units.values():
        if u['cls'] and u['params']:
            name = u['name'].split('.')[-1]
            u['params'][0]['types'] = {u['cls']} | {c for c in classes if method(c, name) == u['id']}

    # Два прохода: типы параметров из первого помогают найти методы во втором
    top = {}
    for last in (False, True):
        for u in units.values():
            env = dict(top.get(u['file'], {}))
            env.update({p['name']: p['types'] for p in u['params']})
            nodes = list(walk(u['body']))
            for n in nodes:
                if n[0] == 'assign':
                    env[n[1]] = env.get(n[1], set()) | types_of(n[2], env)
            if u['line'] == 1 and u['name'] == '(запуск файла)':
                top[u['file']] = env
            u['calls'], u['returns'] = [], []
            for n in nodes:
                if n[0] == 'return' and n[1]:
                    u['returns'].append({'expr': show(n[1]), 'types': sorted(types_of(n[1], env)), 'line': n[2]})
                if n[0] == 'input':
                    u['io'].add('ввод с клавиатуры')
                if n[0] in ('print', 'println'):
                    u['io'].add('вывод на экран')
                if n[0] != 'func_call':
                    continue
                callee, args = n[1], n[2]
                if callee[0] == 'member_access' and callee[1][0] == 'var' and callee[1][1] in ('file', 'http', 'os'):
                    u['io'].add(show(callee))
                for uid, sure in targets(u, callee, env):
                    u['calls'].append({'to': uid, 'args': [show(a) for a in args], 'line': n[3], 'sure': sure})
                    if sure:
                        params = units[uid]['params']
                        if units[uid]['cls'] and params:
                            params = params[1:]
                        for p, a in zip(params, args):
                            p['types'] |= types_of(a, env)
                            if last and show(a) not in p['values']:
                                p['values'].append(show(a))

    for u in units.values():
        del u['body']
        u['io'] = sorted(u['io'])
        for p in u['params']:
            p['types'] = sorted(p['types'])
    return list(units.values())


def render(files, units, title):
    data = {'units': units, 'files': [
        {'name': k, 'src': f['src'], 'errors': f['errors'],
         'imports': [d or f'{n} (внешний)' for n, d in f['imports'].items()]} for k, f in files.items()]}
    blob = json.dumps(data, ensure_ascii=False).replace('<', '\\u003c')
    safe = title.replace('&', '&amp;').replace('<', '&lt;')
    return PAGE.replace('__TITLE__', safe).replace('__DATA__', blob)


def native_docs_create(args):
    if len(args) not in (1, 2):
        raise TypeError("docs.create(путь, [куда_сохранить]) принимает 1 или 2 аргумента")
    files = load_project(args[0])
    out = args[1] if len(args) == 2 else 'docs.html'
    html = render(files, analyze(files), os.path.basename(os.path.abspath(args[0])))
    with open(out, 'w', encoding='utf-8') as f:
        f.write(html)
    return os.path.abspath(out)


PAGE = r"""<!DOCTYPE html>
<html lang="ru"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__: документация</title>
<style>
:root{--bg:#eef1f6;--card:#fff;--ink:#182033;--dim:#66708a;--line:#cbd2e0;--in:#0b7a75;--out:#b4521e;color-scheme:light dark}
@media(prefers-color-scheme:dark){:root{--bg:#141a29;--card:#1d2538;--ink:#e6eaf4;--dim:#98a2bd;--line:#36415c;--in:#4fd1c5;--out:#f2a065}}
body{margin:0;padding:24px;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,sans-serif}
h1,h2,h3{margin:24px 0 8px}
pre,code,.node{font-family:ui-monospace,Consolas,monospace;font-size:13px}
.box,#info,pre{background:var(--card);border:1px solid var(--line);border-radius:6px;padding:12px}
#map{position:relative;display:flex;gap:90px;overflow-x:auto;padding:8px 40px;align-items:flex-start}
#map svg{position:absolute;left:0;top:0;pointer-events:none;fill:none}
.box{min-width:190px}.box b{display:block;margin-bottom:8px}
.node{display:block;width:100%;margin:6px 0;padding:6px 8px;text-align:left;background:none;color:inherit;border:1px solid var(--line);border-radius:4px;cursor:pointer}
.node.sel{border:2px solid var(--ink)}.node.in{border-color:var(--in)}.node.out{border-color:var(--out)}
path{stroke:var(--line);stroke-width:1.5}path.guess{stroke-dasharray:5 4}
path.in{stroke:var(--in);stroke-width:2.5}path.out{stroke:var(--out);stroke-width:2.5}
#info{position:sticky;bottom:0;max-height:40vh;overflow:auto}
a{color:inherit;cursor:pointer;text-decoration:underline}
.dim{color:var(--dim)}
pre{overflow-x:auto}pre span{display:block}pre span.hl{background:rgba(120,140,255,.22)}
pre i{display:inline-block;width:4ch;margin-right:12px;text-align:right;color:var(--dim);font-style:normal;user-select:none}
</style></head><body>
<h1>__TITLE__</h1>
<p class="dim">Нажмите на функцию. Бирюзовым показано, кто её вызывает, оранжевым, кого вызывает она. Пунктир означает, что связь угадана по имени метода.</p>
<h2>Карта проекта</h2><div id="map"></div><div id="info" class="dim">Функция не выбрана.</div>
<h2>Код</h2><div id="code"></div>
<script>
const D=__DATA__, U=Object.fromEntries(D.units.map(u=>[u.id,u])), $=id=>document.getElementById(id);
const el=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e};
const map=$('map'), nodes={}, NS='http://www.w3.org/2000/svg';
let selected;
D.files.forEach((f,i)=>{
  const box=el('div',undefined,'box');box.append(el('b',f.name));
  if(f.imports.length)box.append(el('div','подключает: '+f.imports.join(', '),'dim'));
  D.units.filter(u=>u.file===f.name).forEach(u=>{
    const b=el('button',u.name+(u.line&&u.name[0]!=='('?'('+u.params.map(p=>p.name).join(', ')+')':''),'node');
    b.onclick=()=>select(u.id);nodes[u.id]=b;box.append(b)});
  map.append(box);
  const h=el('h3',f.name),pre=el('pre');
  f.errors.forEach(e=>$('code').append(el('p','Ошибка разбора, '+e)));
  f.src.split('\n').forEach((t,n)=>{const s=el('span');s.id=i+':'+(n+1);s.append(el('i',n+1),t.replace(/\r$/,''));pre.append(s)});
  $('code').append(h,pre)});
const svg=document.createElementNS(NS,'svg');map.append(svg);
function draw(){
  svg.replaceChildren();svg.setAttribute('width',0);svg.setAttribute('height',0);
  svg.setAttribute('width',map.scrollWidth);svg.setAttribute('height',map.scrollHeight);
  const m=map.getBoundingClientRect();
  D.units.forEach(u=>u.calls.forEach(c=>{
    const a=nodes[u.id].getBoundingClientRect(),b=nodes[c.to].getBoundingClientRect();
    const x=v=>v-m.left+map.scrollLeft, y=r=>r.top-m.top+r.height/2;
    const same=Math.abs(a.left-b.left)<5, right=b.left>a.left;
    const x1=x(same||right?a.right:a.left), x2=x(same||!right?b.right:b.left);
    const k=same?36:(right?60:-60), p=document.createElementNS(NS,'path');
    p.setAttribute('d',`M${x1} ${y(a)}C${x1+k} ${y(a)} ${x2+(same?k:-k)} ${y(b)} ${x2} ${y(b)}`);
    const cls=[c.sure?'':'guess',u.id===selected?'out':c.to===selected?'in':''].join(' ').trim();
    if(cls)p.setAttribute('class',cls);svg.append(p)}))}
function link(id,extra){const d=el('div'),a=el('a',U[id].file+' › '+U[id].name);a.onclick=()=>select(id);d.append(a,extra||'');return d}
function select(id){
  selected=id;const u=U[id],info=$('info');info.className='';info.replaceChildren();
  const callers=D.units.flatMap(x=>x.calls.filter(c=>c.to===id).map(c=>[x,c]));
  Object.entries(nodes).forEach(([k,b])=>b.className='node'+(k===id?' sel':callers.some(([x])=>x.id===k)?' in':u.calls.some(c=>c.to===k)?' out':''));
  const head=(t,list)=>{if(list.length){info.append(el('h3',t),...list)}};
  info.append(el('b',u.file+' › '+u.name+', строки '+u.line+'-'+u.end));
  if(u.doc)info.append(el('div',u.doc));
  head('Принимает',u.params.map(p=>el('div',p.name+': '+(p.types.join(' | ')||'тип не определён')+(p.values.length?'. Передают: '+p.values.join(', '):''))));
  head('Возвращает',u.returns.map(r=>el('div',r.expr+(r.types.length?' → '+r.types.join(' | '):'')+' (строка '+r.line+')')));
  head('Кто вызывает',callers.map(([x,c])=>link(x.id,' передаёт ('+c.args.join(', ')+'), строка '+c.line)));
  head('Кого вызывает',u.calls.map(c=>link(c.to,' ← ('+c.args.join(', ')+')'+(c.sure?'':' предположительно'))));
  head('Ввод и вывод',u.io.map(t=>el('div',t)));
  const i=D.files.findIndex(f=>f.name===u.file);
  document.querySelectorAll('.hl').forEach(s=>s.classList.remove('hl'));
  if(u.name[0]!=='(')for(let n=u.line;n<=u.end;n++)$(i+':'+n).classList.add('hl');
  const a=el('a','Показать в коде');a.onclick=()=>$(i+':'+u.line).scrollIntoView({behavior:'smooth'});info.append(a);
  draw()}
addEventListener('resize',draw);draw();
</script></body></html>
"""
