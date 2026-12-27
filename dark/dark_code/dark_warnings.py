# Copyright 2026 Dark.Tehno
# Licensed under the Apache License, Version 2.0
"""Предупреждение о локальной переменной, совпадающей по имени с глобальной."""
from dark_code.lexer import lex
from dark_code.parser import Parser


def _nodes(node):
    """Узлы выражения или блока по порядку, без вложенных функций и классов."""
    if isinstance(node, tuple) and node and node[0] in ('func_def', 'class_def'):
        return
    if isinstance(node, (tuple, list)):
        yield node
        if isinstance(node, tuple) and node[:1] == ('str',) and len(node) == 4 and node[2] == '`':
            for part in node[1].replace('{{', '').replace('}}', '').split('{')[1:]:
                try:
                    yield from _nodes(Parser(lex(part.split('}')[0])).expr())
                except Exception:
                    pass
        for child in node:
            yield from _nodes(child)


def _events(body):
    """('read' | 'write' | 'update', имя, строка) в порядке выполнения."""
    for n in _nodes(body):
        if not isinstance(n, tuple) or not n:
            continue
        if n[0] == 'assign':
            # значение читается раньше, чем происходит запись
            for v in _nodes(n[2]):
                if isinstance(v, tuple) and v[:1] == ('var',):
                    yield 'read', v[1], n[3]
            yield 'write', n[1], n[3]
        elif n[0] == 'aug_assign' and n[1][0] == 'var':
            yield 'update', n[1][1], n[4]
        elif n[0] == 'multi_assign':
            for target in n[1]:
                if target[0] == 'var':
                    yield 'write', target[1], n[3]
        elif n[0] == 'var':
            yield 'read', n[1], n[2]


def _functions(body):
    for n in _nodes_with_defs(body):
        yield n


def _nodes_with_defs(node):
    if isinstance(node, (tuple, list)):
        if isinstance(node, tuple) and node and node[0] == 'func_def':
            yield node
        for child in node:
            yield from _nodes_with_defs(child)


def find_warnings(ast):
    """[(строка, текст)]. Предупреждаем только там, где это похоже на ошибку:
    имя читают до присваивания (x = x + 1) или присваивают и больше не читают.
    Обычные временные переменные и имена с '_' в начале не трогаются."""
    top = {name for kind, name, _ in _events(ast[1]) if kind == 'write'}
    result = []
    for _, func, params, body, _line in _functions(ast[1]):
        events = list(_events(body))
        inner = list(_nodes_with_defs(body))
        for name in sorted(top - set(params)):
            if name.startswith('_'):
                continue
            own = [(k, line) for k, n, line in events if n == name]
            writes = [line for k, line in own if k != 'read']
            if not writes:
                continue
            used_by_inner = any(n == name for f in inner for _, n, _ in _events(f[3]))
            read_first = own[0][0] != 'write'
            never_read = not used_by_inner and all(k == 'write' for k, _ in own)
            if read_first or never_read:
                result.append((writes[0], f"в функции '{func}' присваивание '{name}' создаёт локальную "
                                          f"переменную, глобальная '{name}' не изменится"))
    return sorted(result)
