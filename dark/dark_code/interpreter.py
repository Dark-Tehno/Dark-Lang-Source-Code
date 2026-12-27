# Copyright 2026 Dark.Tehno
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
import os
import sys
import inspect
from dark_code.native_modules import NATIVE_MODULES
from dark_code.dark_exceptions import DarkRuntimeError, DarkError
from dark_code.lexer import lex
from dark_code.parser import Parser
from dark_code.dark_warnings import find_warnings

# requests нужен только для импорта модулей по http(s); тянуть его при каждом
# запуске стоит сотни миллисекунд, поэтому импортируется лениво.
_requests = None

def _get_requests():
    global _requests
    if _requests is None:
        import requests
        _requests = requests
    return _requests

class DarkClass:
    def __init__(self, name, base_class, methods):
        self.name = name
        self.base_class = base_class
        self.methods = methods

    def find_method(self, name):
        if name in self.methods:
            return self.methods[name]
        if self.base_class:
            return self.base_class.find_method(name)
        return None

class DarkInstance:
    def __init__(self, klass):
        self.klass = klass
        self.fields = {}
    
    def __str__(self):
        return f"<instance of {self.klass.name} object at {hex(id(self))}>"

class BoundMethod:
    def __init__(self, instance, function):
        self.instance = instance
        self.function = function

class Function:
    def __init__(self, name, params, body, definition_scope, definition_file):
        self.name = name
        self.params = params
        self.body = body
        self.definition_scope = definition_scope
        self.definition_file = definition_file

class ReturnSignal(Exception):
    """Оставлен для совместимости: раньше return поднимал это исключение.
    Интерпретатор больше его не использует (return пробрасывается возвращаемым
    значением), но класс экспортируется через dark_lang.py."""
    def __init__(self, value):
        self.value = value


class _Return:
    """Сентинел: оператор return вернул значение. Пробрасывается наверх
    циклами и ветвлениями без исключений (raise в Python заметно дороже)."""
    __slots__ = ('value',)

    def __init__(self, value):
        self.value = value


class _LoopSignal:
    """Сентинелы break и continue, пробрасываются так же, как _Return."""
    __slots__ = ()


_BREAK, _CONTINUE = _LoopSignal(), _LoopSignal()


class SuperRef:
    """Значение имени super внутри методов: поиск начинается с родителя."""
    def __init__(self, base_class):
        self.base_class = base_class


class Scope:
    """Цепочка областей видимости вместо копирования словаря на каждый вызов.

    Раньше определение функции делало снимок окружения (`dict(current_env)`),
    а каждый вызов копировал его снова. Теперь вызов создаёт пустой Scope со
    ссылкой на область определения за O(1), а поиск имени идёт вверх по цепочке.
    Запись всегда идёт в текущую область: присваивание внутри функции создаёт
    локальную переменную, как и раньше (снимок не видел последующих записей).

    Отличие от снимка: чтение видит переменные, объявленные в объемлющей
    области позже самой функции. Это чинит взаимную рекурсию функций,
    объявленных позже, и не меняет поведение программ, где всё объявлено до
    использования.
    """
    __slots__ = ('vars', 'parent')

    def __init__(self, parent=None):
        self.vars = {}
        self.parent = parent

    def lookup(self, name):
        scope = self
        while scope is not None:
            value = scope.vars.get(name, _MISSING)
            if value is not _MISSING:
                return value
            scope = scope.parent
        return _MISSING

    def get(self, name, default=None):
        value = self.lookup(name)
        return default if value is _MISSING else value

    def __contains__(self, name):
        return self.lookup(name) is not _MISSING

    def __getitem__(self, name):
        value = self.lookup(name)
        if value is _MISSING:
            raise KeyError(name)
        return value

    def __setitem__(self, name, value):
        self.vars[name] = value

    # Нативные расширения получают env и раньше видели обычный dict. Чтобы не
    # ломать сторонние расширения, Scope поддерживает основные операции dict.
    # Чтение идёт по всей цепочке, запись - в текущую область.
    def _flat(self):
        chain = []
        scope = self
        while scope is not None:
            chain.append(scope.vars)
            scope = scope.parent
        merged = {}
        for layer in reversed(chain):
            merged.update(layer)
        return merged

    def items(self):
        return self._flat().items()

    def keys(self):
        return self._flat().keys()

    def values(self):
        return self._flat().values()

    def __iter__(self):
        return iter(self._flat())

    def __len__(self):
        return len(self._flat())

    def update(self, *args, **kwargs):
        self.vars.update(*args, **kwargs)

    def setdefault(self, name, default=None):
        value = self.lookup(name)
        if value is _MISSING:
            self.vars[name] = default
            return default
        return value

    def pop(self, name, *default):
        return self.vars.pop(name, *default)


_MISSING = object()

# Методы встроенных типов. Раньше этот словарь (со всеми лямбдами) строился
# заново при каждом вызове run(), а run() вызывается на каждый импорт модуля.
BUILTIN_METHODS = {
    str: {
        'upper': (0, lambda o, a: o.upper()),
        'lower': (0, lambda o, a: o.lower()),
        'strip': (0, lambda o, a: o.strip()),
        'len':   (0, lambda o, a: len(o)),
        'startswith': (1, lambda o, a: o.startswith(a[0])),
        'endswith': (1, lambda o, a: o.endswith(a[0])),
        'find':  (1, lambda o, a: o.find(a[0])),
        'replace': (2, lambda o, a: o.replace(a[0], a[1])),
        'split': (1, lambda o, a: o.split(a[0])),
        'join':  (1, lambda o, a: a[0].join(o)),
    },
    list: {
        'len':    (0, lambda o, a: len(o)),
        'append': (1, lambda o, a: o.append(a[0]) or 0),
        'pop':    (0, lambda o, a: o.pop()),
        'insert': (2, lambda o, a: o.insert(a[0], a[1]) or 0),
        'remove': (1, lambda o, a: o.remove(a[0]) or 0),
        'index':  (1, lambda o, a: o.index(a[0])),
        'count':  (1, lambda o, a: o.count(a[0])),
        'reverse': (0, lambda o, a: o.reverse()),
        'sort':   (0, lambda o, a: o.sort()),
        'clear':  (0, lambda o, a: o.clear()),
    },
    dict: {
        'len':  (0, lambda o, a: len(o)),
        'keys': (0, lambda o, a: list(o.keys())),
        'values': (0, lambda o, a: list(o.values())),
        'items': (0, lambda o, a: list(o.items())),
        'get':  (1, lambda o, a: o.get(a[0], None)),
        'pop':  (1, lambda o, a: o.pop(a[0], None)),
        'popitem': (0, lambda o, a: o.popitem()),
        'clear': (0, lambda o, a: o.clear()),
        'update': (1, lambda o, a: o.update(a[0])),
        'setdefault': (2, lambda o, a: o.setdefault(a[0], a[1])),
    }
}

# Отображение операторов в имена методов. Раньше оба словаря создавались
# заново при каждой бинарной операции.
_OP_TO_RMETHOD = {
    '+': '__radd__',
    '-': '__rsub__',
    '*': '__rmul__',
    '/': '__rdiv__',
    '%': '__rmod__',
}
_OP_TO_METHOD = {
    '+': '__add__',
    '-': '__sub__',
    '*': '__mul__',
    '/': '__div__',
    '%': '__mod__',
    '<': '__lt__',
    '>': '__gt__',
    '<=': '__le__',
    '>=': '__ge__',
    '==': '__eq__',
    '!=': '__ne__',
    '<>': '__ne__',
}

# Сигнатуры нативных функций считаются один раз: inspect.signature на каждый
# вызов был одной из самых дорогих операций при вызове встроенных функций.
_SIG_CACHE = {}

def _signature_wants_env(func):
    try:
        return 'env' in inspect.signature(func).parameters
    except (TypeError, ValueError):
        return False


def _native_wants_env(func):
    # Ключ - сам объект, а не id(): кэш держит ссылку, поэтому id не может
    # быть переиспользован другим объектом после сборки мусора.
    try:
        cached = _SIG_CACHE.get(func)
    except TypeError:  # нехешируемый вызываемый объект
        return _signature_wants_env(func)
    if cached is None:
        cached = _signature_wants_env(func)
        _SIG_CACHE[func] = cached
    return cached


def run(ast, env=None, source_name='<string>', script_dir=None, imported_files=None, modules=None, use_with_python=False, use_tkinter=True, denv_path=None, dark_root_dir=None):
    if script_dir is None: script_dir = '.'
    if imported_files is None: imported_files = set()
    if modules is None: modules = {}
    module_search_paths = [
        script_dir,
        os.path.join(dark_root_dir, 'code'),
    ]

    if denv_path:
        denv_extensions_path = os.path.join(denv_path, 'dark_extensions')
        module_search_paths.insert(0, denv_extensions_path)

    # env может прийти словарём извне (REPL, импорт модуля, расширения) или уже
    # быть Scope при рекурсивном вызове. Словарь используется как есть, а не
    # копируется: вызывающий код (REPL, modules[name]) должен видеть записи.
    if isinstance(env, Scope):
        root = env
    else:
        root = Scope()
        if env is not None:
            root.vars = env
        env = root
    env['dark_root_dir'] = dark_root_dir

    if use_with_python:
        from dark_code.native_modules import native_python_exec
        modules['python'] = {'exec': lambda args: native_python_exec(args, env.vars)}

    def _dark_obj_to_str(val, current_env):
        """Преобразует объект Dark в строку, вызывая __str__ если он есть."""
        if isinstance(val, DarkInstance):
            str_method = val.klass.find_method('__str__')
            if str_method:
                try:
                    bound_str_method = BoundMethod(val, str_method)
                    result = call_dark_function(bound_str_method.function, [bound_str_method.instance], self_instance=bound_str_method.instance)
                    return result
                except DarkRuntimeError as e:
                    raise e
            return str(val) 
        return 'none' if val is None else str(val)

    def _interpolate_string(raw, current_env, line):
        """Подставляет в строку-бэктик значения выражений из '{...}'.
        '{{' и '}}' — экранированные литеральные скобки."""
        out = []
        i, n = 0, len(raw)
        while i < n:
            ch = raw[i]
            if ch == '{' and i + 1 < n and raw[i + 1] == '{':
                out.append('{'); i += 2; continue
            if ch == '}' and i + 1 < n and raw[i + 1] == '}':
                out.append('}'); i += 2; continue
            if ch == '{':
                depth = 1
                j = i + 1
                in_quote = None
                while j < n and depth > 0:
                    c = raw[j]
                    if in_quote:
                        if c == '\\' and j + 1 < n:
                            j += 2
                            continue
                        if c == in_quote:
                            in_quote = None
                    elif c in ('"', "'"):
                        in_quote = c
                    elif c == '{':
                        depth += 1
                    elif c == '}':
                        depth -= 1
                        if depth == 0:
                            break
                    j += 1
                if depth != 0:
                    raise DarkRuntimeError("незакрытая '{' в строке с подстановкой", line=line)
                expr_text = raw[i + 1:j]
                if not expr_text.strip():
                    raise DarkRuntimeError("пустые фигурные скобки '{}' в строке с подстановкой", line=line)
                try:
                    expr_ast = Parser(lex(expr_text)).expr()
                except DarkError as e:
                    raise DarkRuntimeError(f"неверное выражение в подстановке '{{{expr_text}}}': {e}", line=line)
                value = eval_expr(expr_ast, current_env)
                out.append(_dark_obj_to_str(value, current_env))
                i = j + 1
                continue
            if ch == '}':
                raise DarkRuntimeError("одиночная '}' без пары в строке с подстановкой", line=line)
            out.append(ch)
            i += 1
        return ''.join(out)

    def is_truthy(val):
        return not (val is None or val is False or val == 0 or val == "" or (isinstance(val, (list, dict)) and not val)) 

    def call_dark_function(func, args, call_site_line=None, self_instance=None):
        if len(args) != len(func.params):
            raise DarkRuntimeError(f"Функция '{func.name}' ожидает {len(func.params)} аргументов, но было передано {len(args)} аргументов", line=call_site_line)

        # Новая область за O(1): родитель - область, где функция была определена.
        call_env = Scope(func.definition_scope)

        current_self = env.get('__current_self__')
        if current_self is not None:
            call_env['__current_self__'] = current_self
        if self_instance:
            call_env['__current_self__'] = self_instance
        for param_name, arg_val in zip(func.params, args):
            call_env[param_name] = arg_val
        try:
            for stmt_node in func.body:
                result = run_stmt(stmt_node, call_env)
                if isinstance(result, _Return):
                    return result.value
        except DarkRuntimeError as e:
            context_name = f"функция '{func.name}'"
            if self_instance:
                context_name = f"метод '{func.name}' класса '{self_instance.klass.name}'"

            e.add_trace(func.definition_file, call_site_line, context_name)
            raise e
        return 0 

    def _resolve_member(obj, obj_node, member_name, current_env, line):
        """Доступ к члену уже вычисленного объекта. Вынесено отдельно, чтобы
        вызов obj.method() вычислял obj ровно один раз."""
        if isinstance(obj, DarkInstance):
            if member_name.startswith('__'):
                current_self = current_env.get('__current_self__')
                if current_self is not obj:
                    raise DarkRuntimeError(f"не удается получить доступ к приватному атрибуту или методу '{member_name}' объекта '{obj.klass.name}'", line=line)

            if member_name in obj.fields:
                return obj.fields[member_name]

            method = obj.klass.find_method(member_name)
            if method:
                return BoundMethod(obj, method)

            raise DarkRuntimeError(f"объект '{obj.klass.name}' не имеет атрибута '{member_name}'", line=line)

        if isinstance(obj, dict):
            if member_name in obj:
                return obj[member_name]
            if obj_node[0] == 'var' and len(obj_node) > 1 and obj_node[1] in modules:
                raise DarkRuntimeError(f"в модуле '{obj_node[1]}' не найден член '{member_name}'", line=line)
            raise DarkRuntimeError(f"в словаре не найден ключ '{member_name}'", line=line)

        if type(obj) in BUILTIN_METHODS and member_name in BUILTIN_METHODS[type(obj)]:
            return "builtin_method"
        raise DarkRuntimeError(f"объект типа '{type(obj).__name__}' не поддерживает доступ к членам через точку", line=line)

    def eval_expr(node, current_env):
        t = node[0]
        if t in ('num', 'float'):
            return node[1]
        if t == 'none':
            return None
        if t == 'const':
            return node[1]
        if t == 'var':
            name = node[1]
            value = current_env.lookup(name)
            if value is not _MISSING:
                return value
            if name in modules:
                return modules[name]
            raise DarkRuntimeError(f"имя '{name}' не определено")
        if t == 'binop':
            op, a_node, b_node, line = node[1], node[2], node[3], node[4]
            a = eval_expr(a_node, current_env)
            b = eval_expr(b_node, current_env)

            # Числа проверяются первыми: это самый частый случай, а проверки
            # isinstance(DarkInstance) и строк раньше стояли впереди него.
            a_type = type(a)
            b_type = type(b)
            if (a_type is int or a_type is float) and (b_type is int or b_type is float):
                if op == '+': return a + b
                if op == '-': return a - b
                if op == '*': return a * b
                if op == '/':
                    if b == 0: raise DarkRuntimeError("деление на ноль", line=line)
                    return a / b
                if op == '%':
                    if b == 0: raise DarkRuntimeError("деление на ноль", line=line)
                    return a % b
                if op == '<': return a < b
                if op == '>': return a > b
                if op == '<=': return a <= b
                if op == '>=': return a >= b
                if op == '==': return a == b
                if op == '!=' or op == '<>': return a != b
                raise DarkRuntimeError(f"неподдерживаемый числовой оператор: {op}", line=line)

            if a_type is DarkInstance:
                method_name = _OP_TO_METHOD.get(op)
                if method_name is not None:
                    method = a.klass.find_method(method_name)
                    if method:
                        return call_dark_function(method, [a, b], call_site_line=line, self_instance=a)

            if b_type is DarkInstance:
                rmethod_name = _OP_TO_RMETHOD.get(op)
                if rmethod_name is not None:
                    rmethod = b.klass.find_method(rmethod_name)
                    if rmethod:
                        return call_dark_function(rmethod, [b, a], call_site_line=line, self_instance=b)

            if op == '==':
                return a == b
            if op == '!=' or op == '<>':
                return a != b

            if a_type is str or b_type is str:
                if op == '+':
                    return ('none' if a is None else str(a)) + ('none' if b is None else str(b))
                if op == '<':
                    return str(a) < str(b)
                if op == '>':
                    return str(a) > str(b)
                if op == '<=':
                    return str(a) <= str(b)
                if op == '>=':
                    return str(a) >= str(b)
                raise DarkRuntimeError(f"оператор '{op}' не поддерживается для строк", line=line)

            # Медленный путь для подклассов int/float, в первую очередь bool:
            # в Dark true/false участвуют в арифметике как числа (true + 1 == 2).
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                if op == '+': return a + b
                if op == '-': return a - b
                if op == '*': return a * b
                if op == '/':
                    if b == 0: raise DarkRuntimeError("деление на ноль", line=line)
                    return a / b
                if op == '%':
                    if b == 0: raise DarkRuntimeError("деление на ноль", line=line)
                    return a % b
                if op == '<': return a < b
                if op == '>': return a > b
                if op == '<=': return a <= b
                if op == '>=': return a >= b
                raise DarkRuntimeError(f"неподдерживаемый числовой оператор: {op}", line=line)

            raise DarkRuntimeError(f"неподдерживаемые типы операндов для '{op}': '{a_type.__name__}' и '{b_type.__name__}'", line=line)
        if t == 'func_call':
            callable_node, arg_nodes, line = node[1], node[2], node[3]
            args = [eval_expr(arg, current_env) for arg in arg_nodes]

            # Для obj.method() объект вычисляется один раз. Раньше он считался
            # здесь, а затем ещё раз внутри eval_expr(callable_node), то есть
            # get_obj().method() вызывал get_obj дважды.
            if callable_node[0] == 'member_access':
                if len(callable_node) < 4:
                    raise DarkRuntimeError(f"Внутренняя ошибка: неверно сформирован узел member_access. Возможно, стоит очистить кэш (__darkcache__).", line=line)
                obj_node, method_name = callable_node[1], callable_node[2]
                obj = eval_expr(obj_node, current_env)
                obj_type = type(obj)

                if obj_type is SuperRef:
                    method = obj.base_class.find_method(method_name) if obj.base_class else None
                    if method is None:
                        raise DarkRuntimeError(f"у родительского класса нет метода '{method_name}'", line=line)
                    instance = current_env.get('__current_self__')
                    return call_dark_function(method, [instance] + args, line, self_instance=instance)

                if obj_type in BUILTIN_METHODS and method_name in BUILTIN_METHODS[obj_type]:
                    expected_argc, func_lambda = BUILTIN_METHODS[obj_type][method_name]
                    if len(args) != expected_argc:
                        raise DarkRuntimeError(f"метод {obj_type.__name__}.{method_name}() принимает {expected_argc} аргументов, но было передано {len(args)}", line=line)
                    try:
                        return func_lambda(obj, args)
                    except IndexError:
                        raise DarkRuntimeError(f"ошибка выполнения метода {obj_type.__name__}.{method_name}")

                func = _resolve_member(obj, obj_node, method_name, current_env, line)
            else:
                func = eval_expr(callable_node, current_env)


            if isinstance(func, BoundMethod):
                if func.function.name.startswith('__'):
                    current_self = current_env.get('__current_self__')
                    if current_self is not func.instance:
                        raise DarkRuntimeError(f"не удается вызвать приватный метод '{func.function.name}' объекта '{func.instance.klass.name}'", line=line)

                method_args = [func.instance] + args
                return call_dark_function(func.function, method_args, line, self_instance=func.instance)

            if isinstance(func, DarkClass):
                instance = DarkInstance(func)
                constructor = func.find_method('__main__')
                if constructor:
                    constructor_args = [instance] + args
                    call_dark_function(constructor, constructor_args, line, self_instance=instance)
                return instance

            if isinstance(func, Function):
                return call_dark_function(func, args, line)
            
            if callable(func):
                try:
                    if _native_wants_env(func):
                        return func(args, current_env)
                    return func(args)
                except TypeError as e:
                    raise DarkRuntimeError(f"ошибка вызова нативной функции: {e}", line=line) from e

            raise DarkRuntimeError(f"объект не является функцией и не может быть вызван", line=line)
        if t == 'str':
            val, quote, str_line = node[1], node[2], node[3]
            if quote == '`' and '{' in val:
                return _interpolate_string(val, current_env, str_line)
            return val
        if t == 'bool':
            return node[1]
        if t == 'member_access':
            obj_node, member_name, line = node[1], node[2], node[3]
            obj = eval_expr(obj_node, current_env)
            return _resolve_member(obj, obj_node, member_name, current_env, line)
        if t == 'index_access':
            collection_node, index_node, line = node[1], node[2], node[3]
            collection = eval_expr(collection_node, current_env)
            index = eval_expr(index_node, current_env)
            if isinstance(collection, (list, str, dict)):
                try:
                    return collection[index]
                except IndexError:
                    
                    raise DarkRuntimeError(f"индекс {index} вне допустимого диапазона для объекта размером {len(collection)}", line=line)
                except KeyError:
                    
                    raise DarkRuntimeError(f"ключ '{index}' не найден в словаре")
                except TypeError:
                    
                    raise DarkRuntimeError(f"недопустимый тип индекса '{type(index).__name__}' для объекта типа '{type(collection).__name__}'", line=line)
            raise DarkRuntimeError(f"объект типа '{type(collection).__name__}' не поддерживает индексацию", line=line)
        if t == 'logical_op':
            op, left_node, right_node, line = node[1], node[2], node[3], node[4]
            left_val = eval_expr(left_node, current_env)
            if op == 'and':
                if not is_truthy(left_val):
                    return left_val
                return eval_expr(right_node, current_env)
            if op == 'or':
                if is_truthy(left_val):
                    return left_val
                return eval_expr(right_node, current_env)
        if t == 'unary':
            op, expr_node, line = node[1], node[2], node[3]
            val = eval_expr(expr_node, current_env)
            
            if op == 'not':
                return not is_truthy(val)

            if not isinstance(val, (int, float)):
                raise DarkRuntimeError(f"Унарный оператор '{op}' не поддерживается для типа '{type(val).__name__}'", line=line)
            if op == '-':
                return -val
            return val 
        if t == 'list':
            return [eval_expr(elem, current_env) for elem in node[1]]
        if t == 'dict':
            d = {}
            for k_node, v_node in node[1]:
                key = eval_expr(k_node, current_env)
                if not isinstance(key, (str, int, bool)):
                    raise DarkRuntimeError(f"Неразрушимый тип для ключа словаря: {type(key).__name__}")
                value = eval_expr(v_node, current_env)
                d[key] = value
            return d
        if t == 'input':
            try:
                return input()
            except (ValueError, EOFError):
                return ""
        if t == 'enumerate':
            val = eval_expr(node[1], current_env)
            if not isinstance(val, (list, str)):
                raise DarkRuntimeError(f"объект типа '{type(val).__name__}' не является итерируемым", line=node[-1])
            result = []
            for i in range(len(val)):
                result.append([i, val[i]])
            return result
        if t == 'to_int':
            val = eval_expr(node[1], current_env)
            try: return int(val)
            except (ValueError, TypeError): raise DarkRuntimeError(f"Не удается преобразовать значение в int")
        if t == 'to_float':
            val = eval_expr(node[1], current_env)
            try: return float(val)
            except (ValueError, TypeError): raise DarkRuntimeError(f"Не удается преобразовать значение в значение float")
        if t == 'to_str':
            val = eval_expr(node[1], current_env)
            return _dark_obj_to_str(val, current_env)
        if t == 'type':
            val = eval_expr(node[1], current_env)
            if isinstance(val, int): return "int"
            if isinstance(val, float): return "float"
            if isinstance(val, str): return "str"
            if isinstance(val, bool): return "bool"
            if isinstance(val, list): return "list"
            if isinstance(val, dict): return "dict"
            if isinstance(val, Function): return "function"
            if isinstance(val, DarkClass): return "class"
            if isinstance(val, DarkInstance): return "instance"
            if isinstance(val, BoundMethod): return "bound_method"
            if isinstance(val, type(None)): return "none"
            return "unknown"

    def run_stmt(s, current_env):
        line = s[-1]
        try:
            typ = s[0]
            if typ == 'assign':
                current_env[s[1]] = eval_expr(s[2], current_env)
            elif typ == 'aug_assign':
                target, op, value_node = s[1], s[2], s[3]
                # объект и индекс вычисляются один раз
                if target[0] == 'var':
                    old = eval_expr(target, current_env)
                else:
                    holder = eval_expr(target[1], current_env)
                    if target[0] == 'index_access':
                        key = eval_expr(target[2], current_env)
                        old = eval_expr(('index_access', ('const', holder), ('const', key), line), current_env)
                    else:
                        old = eval_expr(('member_access', ('const', holder), target[2], line), current_env)
                new = eval_expr(('binop', op, ('const', old), ('const', eval_expr(value_node, current_env)), line), current_env)
                if target[0] == 'var':
                    current_env[target[1]] = new
                elif target[0] == 'index_access':
                    run_stmt(('index_assign', ('const', holder), ('const', key), ('const', new), line), current_env)
                else:
                    run_stmt(('member_assign', ('const', holder), target[2], ('const', new), line), current_env)
            elif typ == 'break':
                return _BREAK
            elif typ == 'continue':
                return _CONTINUE
            elif typ == 'raise':
                raise DarkRuntimeError(_dark_obj_to_str(eval_expr(s[1], current_env), current_env), line=line)
            elif typ == 'expr':
                eval_expr(s[1], current_env)
            elif typ == 'return':
                val_expr = s[1]
                return_val = 0
                if val_expr:
                    return_val = eval_expr(val_expr, current_env)
                return _Return(return_val)
            elif typ == 'if':
                clauses, false_body = s[1], s[2]
                executed = False
                for cond_expr, body in clauses:
                    if is_truthy(eval_expr(cond_expr, current_env)):
                        result = _run_body(body, current_env)
                        if result is not None:
                            return result
                        executed = True
                        break
                if not executed and false_body is not None:
                    result = _run_body(false_body, current_env)
                    if result is not None:
                        return result
            elif typ == 'while':
                while is_truthy(eval_expr(s[1], current_env)):
                    result = _run_body(s[2], current_env)
                    if result is not None:
                        if result is _BREAK: break
                        if result is not _CONTINUE: return result
            elif typ == 'for':
                var_name, iterable_expr, body = s[1], s[2], s[3]
                iterable = eval_expr(iterable_expr, current_env)

                if not isinstance(iterable, (list, str, dict)):
                    raise DarkRuntimeError(f"объект типа '{type(iterable).__name__}' не является итерируемым", line=line)

                items_to_iterate = iterable
                if isinstance(iterable, dict):
                    items_to_iterate = list(iterable.keys())

                for item in items_to_iterate:
                    current_env[var_name] = item
                    result = _run_body(body, current_env)
                    if result is not None:
                        if result is _BREAK: break
                        if result is not _CONTINUE: return result
            elif typ == 'print':
                values = [_dark_obj_to_str(eval_expr(arg, current_env), current_env) for arg in s[1]]
                print(*values, end='')
            elif typ == 'println':
                values = [_dark_obj_to_str(eval_expr(arg, current_env), current_env) for arg in s[1]]
                print(*values)
            elif typ == 'member_assign':
                obj_node, member_name, value_node, line = s[1], s[2], s[3], s[4]
                obj = eval_expr(obj_node, current_env)
                value = eval_expr(value_node, current_env)
                
                if not isinstance(obj, DarkInstance):
                    raise DarkRuntimeError(f"Атрибуты могут быть назначены только экземплярам.", line=line)
                
                if member_name.startswith('__'):
                    current_self = current_env.get('__current_self__')
                    if current_self is not obj:
                        raise DarkRuntimeError(f"не удается установить приватный атрибут '{member_name}' для объекта '{obj.klass.name}'", line=line)

                obj.fields[member_name] = value
            elif typ == 'index_assign':
                collection_node, index_node, value_node = s[1], s[2], s[3]
                collection = eval_expr(collection_node, current_env)
                index = eval_expr(index_node, current_env)
                value = eval_expr(value_node, current_env)
                if isinstance(collection, (list, dict)):
                    if isinstance(collection, list):
                        if not isinstance(index, int):
                            raise DarkRuntimeError(f"индексы списка должны быть целыми числами, а не '{type(index).__name__}'", line=line)
                        if index < -len(collection) or index >= len(collection):
                            raise DarkRuntimeError(f"индекс {index} вне допустимого диапазона для присваивания в списке размером {len(collection)}", line=line)
                        collection[index] = value
                    elif isinstance(collection, dict):
                        if not isinstance(index, (str, int, bool)):
                             raise DarkRuntimeError(f"недопустимый тип ключа для словаря: '{type(index).__name__}'", line=line)
                        collection[index] = value
                else:
                    raise DarkRuntimeError(f"объект типа '{type(collection).__name__}' не поддерживает присваивание по индексу", line=line)
            elif typ == 'func_def':
                name, params, body = s[1], s[2], s[3]
                # Область определения запоминается ссылкой, а не копией словаря.
                # Имя функции записывается и в текущую область (его видят
                # последующие определения), и в саму функцию (рекурсия).
                func = Function(name, params, body, current_env, current_env.get('__file__', '<main>'))
                current_env[name] = func
                func.definition_scope = Scope(current_env)
                func.definition_scope[name] = func
            elif typ == 'class_def':
                name, base_class_name, method_nodes, line = s[1], s[2], s[3], s[4]

                base_class = None
                if base_class_name:
                    base_class = current_env.get(base_class_name)
                    if not isinstance(base_class, DarkClass):
                        raise DarkRuntimeError(f"Базовый класс '{base_class_name}' не найден или не является классом.", line=line)


                methods = {}
                definition_file = current_env.get('__file__', '<main>')
                for method_node in method_nodes:
                    if method_node[0] != 'func_def':
                        raise DarkRuntimeError("Только функции могут быть определены в классе.", line=method_node[4])
                    func_name, params, body, _ = method_node[1], method_node[2], method_node[3], method_node[4]
                    if not params:
                        raise DarkRuntimeError(f"Метод '{func_name}' должен иметь хотя бы один параметр для экземпляра.", line=method_node[4])
                    method_func = Function(func_name, params, body, current_env, definition_file)
                    methods[func_name] = method_func

                new_class = DarkClass(name, base_class, methods)
                current_env[name] = new_class

                # Класс виден методам (в том числе из __main__), но методы
                # одного класса не должны затенять одноимённые функции снаружи,
                # поэтому для методов заводится отдельная область-прослойка.
                method_scope = Scope(current_env)
                method_scope[name] = new_class
                method_scope['super'] = SuperRef(base_class)
                for method in methods.values():
                    method.definition_scope = method_scope
            elif typ == 'multi_assign':
                targets, value_nodes, line = s[1], s[2], s[3]

                if len(value_nodes) == 1:
                    values_to_unpack = eval_expr(value_nodes[0], current_env)
                    if not isinstance(values_to_unpack, (list, str)):
                        raise DarkRuntimeError(f"не удается распаковать неитерируемый объект типа '{type(values_to_unpack).__name__}'", line=line)
                else:
                    values_to_unpack = [eval_expr(v_node, current_env) for v_node in value_nodes]

                if len(targets) != len(values_to_unpack):
                    if len(targets) < len(values_to_unpack):
                        raise DarkRuntimeError(f"слишком много значений для распаковки (ожидалось {len(targets)}, получено {len(values_to_unpack)})", line=line)
                    else:
                        raise DarkRuntimeError(f"недостаточно значений для распаковки (ожидалось {len(targets)}, получено {len(values_to_unpack)})", line=line)

                for target_node, value in zip(targets, values_to_unpack):
                    target_type = target_node[0]
                    if target_type == 'var':
                        var_name = target_node[1]
                        current_env[var_name] = value
                    elif target_type == 'index_access':
                        collection_node, index_node, _ = target_node[1], target_node[2], target_node[3]
                        collection = eval_expr(collection_node, current_env)
                        index = eval_expr(index_node, current_env)
                        if isinstance(collection, list):
                            if not isinstance(index, int):
                                raise DarkRuntimeError(f"индексы списка должны быть целыми числами, а не '{type(index).__name__}'", line=line)
                            if index < -len(collection) or index >= len(collection):
                                raise DarkRuntimeError(f"индекс {index} вне допустимого диапазона для присваивания в списке размером {len(collection)}", line=line)
                            collection[index] = value
                        elif isinstance(collection, dict):
                            if not isinstance(index, (str, int, bool)):
                                 raise DarkRuntimeError(f"недопустимый тип ключа для словаря: '{type(index).__name__}'", line=line)
                            collection[index] = value
                        else:
                            raise DarkRuntimeError(f"объект типа '{type(collection).__name__}' не поддерживает присваивание по индексу", line=line)
                    elif target_type == 'member_access':
                        obj_node, member_name, _ = target_node[1], target_node[2], target_node[3]
                        obj = eval_expr(obj_node, current_env)
                        if not isinstance(obj, DarkInstance):
                            raise DarkRuntimeError(f"Атрибуты могут быть назначены только экземплярам.", line=line)
                        
                        if member_name.startswith('__'):
                            current_self = current_env.get('__current_self__')
                            if current_self is not obj:
                                raise DarkRuntimeError(f"не удается установить приватный атрибут '{member_name}' для объекта '{obj.klass.name}'", line=line)

                        obj.fields[member_name] = value
            elif typ == 'try_except':
                try_body, except_var, except_body, line = s[1], s[2], s[3], s[4]
                try:
                    result = _run_body(try_body, current_env)
                    if result is not None:
                        return result
                except DarkRuntimeError as e:
                    except_env = Scope(current_env)

                    if except_var:
                        error_obj = {
                            'message': str(e.message),
                            'line': e.line,
                            'col': e.col
                        }
                        except_env[except_var] = error_obj

                    result = _run_body(except_body, except_env)
                    if result is not None:
                        return result
            elif typ == 'assert':
                condition, message = s[1], s[2]
                if not is_truthy(eval_expr(condition, current_env)):
                    print(eval_expr(message, current_env) if message else "Ошибка")
            elif typ == 'import':
                module_name_node = s[1]
                if isinstance(module_name_node, tuple):
                    module_name = module_name_node[0]
                else:
                    module_name = module_name_node

                if module_name in modules:
                    return 

                if module_name in NATIVE_MODULES:
                    modules[module_name] = NATIVE_MODULES[module_name]
                    return
                if module_name.startswith('http://') or module_name.startswith('https://'):
                    if module_name in imported_files:
                        return
                    
                    try:
                        response = _get_requests().get(module_name)
                        response.raise_for_status()
                        src = response.text
                    except Exception as e:
                        raise DarkRuntimeError(f"не удалось загрузить удаленный модуль '{module_name}': {e}", line=line)
                    imported_files.add(module_name)
                    
                    try:
                        tokens = lex(src)
                        module_ast = Parser(tokens).parse()
                        module_env = {}
                        modules[module_name] = module_env
                        module_env['__file__'] = module_name
                        
                        run(module_ast, env=module_env, source_name=module_name, script_dir=script_dir, imported_files=imported_files, modules=modules, use_with_python=use_with_python, denv_path=denv_path, dark_root_dir=dark_root_dir)
                    except DarkError as e:
                        raise DarkRuntimeError(f"Ошибка в удаленном модуле '{module_name}':\n{e}", line=line)
                    return

                py_module_info = None
                module_path = None 

                for path in module_search_paths:
                    if not os.path.isdir(path):
                        continue
                    potential_pkg_path = os.path.join(path, module_name)
                    init_py_path = os.path.join(potential_pkg_path, '__init__.py')
                    if os.path.isdir(potential_pkg_path) and os.path.exists(init_py_path):
                        py_module_info = {'path': init_py_path, 'name': module_name, 'dir': path}
                        break

                    potential_py_path = os.path.join(path, module_name + ".py")
                    if os.path.exists(potential_py_path):
                        py_module_info = {'path': potential_py_path, 'name': module_name, 'dir': path}
                        break
                
                if py_module_info:
                    try:
                        ext_dir = py_module_info['dir']
                        if ext_dir not in sys.path:
                            sys.path.insert(0, ext_dir)
                        
                        py_module = __import__(py_module_info['name'])
                        
                        if hasattr(py_module, 'get_module') and callable(py_module.get_module):
                            get_module_parameters = inspect.signature(py_module.get_module).parameters
                            get_module_kwargs = {'use_tkinter': use_tkinter}
                            if 'call_dark_function' in get_module_parameters or any(
                                parameter.kind == inspect.Parameter.VAR_KEYWORD
                                for parameter in get_module_parameters.values()
                            ):
                                get_module_kwargs['call_dark_function'] = call_dark_function
                            modules[module_name] = py_module.get_module(**get_module_kwargs)
                            return
                        else:
                            if os.path.isdir(os.path.join(ext_dir, module_name)):
                                raise DarkRuntimeError(f"Расширение Python '{module_name}' (пакет) не имеет функции 'get_module' в файле __init__.py.", line=line)
                            else:
                                raise DarkRuntimeError(f"Расширение Python '{module_name}' (файл) не имеет вызываемой функции 'get_module'.", line=line)
                    except ImportError as e:
                        raise DarkRuntimeError(f"Не удалось импортировать расширение Python '{module_name}': {e}", line=line)
                    except Exception as e:
                        raise DarkRuntimeError(f"Ошибка при загрузке расширения Python  '{module_name}': {e}", line=line)

                if not py_module_info:
                    for path in module_search_paths:
                        potential_dark_path = os.path.join(path, module_name + ".dark")
                        if os.path.exists(potential_dark_path):
                            module_path = potential_dark_path
                            break

                canonical_path = os.path.abspath(module_path)

                if not canonical_path:
                    raise DarkRuntimeError(f"не удалось найти модуль или Python-расширение: '{module_name}'", line=line)
                else:
                    if canonical_path in imported_files:
                        return

                    imported_files.add(canonical_path)

                    with open(canonical_path, 'r', encoding='utf-8') as f:
                        src = f.read()
                    try:
                        tokens = lex(src)
                        module_ast = Parser(tokens).parse()
                        module_dir = os.path.dirname(canonical_path)
                        module_env = {}
                        modules[module_name] = module_env
                        module_env['__file__'] = canonical_path 
                        
                        run(module_ast, env=module_env, script_dir=module_dir, imported_files=imported_files, modules=modules, use_with_python=use_with_python, denv_path=denv_path, dark_root_dir=dark_root_dir)
                    except DarkError as e:
                        raise DarkRuntimeError(f"Ошибка в модуле '{module_name}' ({canonical_path}):\n{e}", line=line)
            elif typ == 'from_import':
                module_name_node, names, line = s[1], s[2], s[3]
                
                if isinstance(module_name_node, tuple):
                    module_name = module_name_node[0]
                else:
                    module_name = module_name_node
                
                was_already_loaded = module_name in modules
                import_stmt_node = ('import', module_name_node, line)
                run_stmt(import_stmt_node, current_env)

                if module_name not in modules:
                    raise DarkRuntimeError(f"Не удалось загрузить модуль '{module_name}' для импорта имен.", line=line)
                
                module_env = modules[module_name]

                if not was_already_loaded:
                    modules.pop(module_name, None)

                for name_to_import in names:
                    if name_to_import in module_env:
                        current_env[name_to_import] = module_env[name_to_import]
                    else:
                        raise DarkRuntimeError(f"Имя '{name_to_import}' не найдено в модуле '{module_name}'.", line=line)

        except (TypeError, NameError, RuntimeError, IndexError, KeyError, DarkRuntimeError, DarkError) as e:
            if isinstance(e, DarkRuntimeError):
                e.line = e.line or line
                raise e
            raise DarkRuntimeError(str(e), line=line)

    def _run_body(body, current_env):
        """Выполняет список операторов и пробрасывает return наверх."""
        for stmt_node in body:
            result = run_stmt(stmt_node, current_env)
            if result is not None:
                return result
        return None

    try:
        if '__file__' not in env:
            env['__file__'] = os.path.abspath(source_name)
        if source_name != '<repl>' and not os.environ.get('DARK_NO_WARNINGS'):
            for w_line, w_text in find_warnings(ast):
                print(f"Предупреждение в файле {env['__file__']}:{w_line}:1: {w_text}", file=sys.stderr)
        result = _run_body(ast[1], env)
        if isinstance(result, _Return):
            return result.value
    except ReturnSignal as e:
        # Совместимость: return из кода, выполненного через нативный python.exec.
        return e.value
    return None