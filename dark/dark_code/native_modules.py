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
import random as python_random
# dark_http и dark_weather импортируют requests на уровне модуля, поэтому
# грузятся только при первом обращении к соответствующему модулю, а не при
# каждом запуске интерпретатора.
from dark_code.dark_extensions.dark_color import *
from dark_code.dark_extensions.dark_math import *
from dark_code.dark_extensions.dark_os import *
from dark_code.dark_extensions.dark_stdlib import *
from dark_code.dark_extensions.dark_time import *
from dark_code.dark_extensions.dark_vsp210 import *
from dark_code.dark_extensions.dark_file import *
from dark_code.dark_extensions.dark_docs import *

# Импорты внутри функций написаны с литеральными именами намеренно: Nuitka
# находит модули для упаковки по статическим импортам и не увидит
# importlib.import_module(переменная). Сигнатура (args) сохранена:
# интерпретатор определяет по ней, нужно ли передавать env.
def _http_get(args):
    from dark_code.dark_extensions import dark_http
    return dark_http.native_http_get(args)

def _http_post(args):
    from dark_code.dark_extensions import dark_http
    return dark_http.native_http_post(args)

def _http_json(args):
    from dark_code.dark_extensions import dark_http
    return dark_http.native_http_json(args)

def _http_text(args):
    from dark_code.dark_extensions import dark_http
    return dark_http.native_http_text(args)

def _weather_initialization(args):
    from dark_code.dark_extensions import dark_weather
    return dark_weather.native_weather_initialization(args)

def _weather_get_weather(args):
    from dark_code.dark_extensions import dark_weather
    return dark_weather.native_weather_get_weather(args)

def native_python_exec(args, env):
    """
    Выполняет строку кода Python.
    Принимает 1 аргумент: строку с кодом.
    Возвращает словарь с локальными переменными после выполнения.
    """
    if len(args) != 1:
        raise TypeError("python_exec() принимает ровно 1 аргумент (строку)")
    code = args[0]
    if not isinstance(code, str):
        raise TypeError("Аргумент python_exec() должен быть строкой")
    
    exec_globals = dict(env)
    exec(code, exec_globals)
    for k, v in exec_globals.items():
        if k == '__builtins__': 
            continue
        if k.startswith('__') and k != '__current_self__':
            continue
        env[k] = v
    return exec_globals


NATIVE_MODULES = {
    'os': {
        'getcwd': native_os_getcwd,
        'path_exists': native_os_path_exists,
        'mkdir': native_os_mkdir,
        'rmdir': native_os_rmdir,
        'remove': native_os_remove,
        'rename': native_os_rename,
        'listdir': native_os_listdir,
        'getsize': native_os_getsize,
        'isdir': native_os_isdir,
        'exit': lambda args: sys.exit(),
        'system': native_os_system
    },
    'math': {
        'sqrt': native_math_sqrt,
        'pow': native_math_pow,
        'floor': native_math_floor,
        'ceil': native_math_ceil,
        'pi': native_math_pi,
        'random': native_math_random,
        'randint': lambda args: python_random.randint(*args),
    },
    'stdlib': {
        'range': native_stdlib_range,
        'list_contains': native_stdlib_list_contains,
        'list_join': native_stdlib_list_join,
        'dict_get': native_stdlib_dict_get,
        'clamp': native_stdlib_clamp,
        'json_decode': native_stdlib_json_decode,        
        'str_split': native_stdlib_str_split,
        'str_upper': native_stdlib_str_upper,
        'str_lower': native_stdlib_str_lower,
        'str_replace': native_stdlib_str_replace,
    },
    'http': {
        'get': _http_get,
        'post': _http_post,
        'json': _http_json,
        'text': _http_text,
    },
    'time': {
        'time': native_time_time,
        'sleep': native_time_sleep,
    },
    'vsp210': {
        'philosophy': lambda args, env: philosophy(args, env.get('dark_root_dir')),
        'history': lambda args, env: history(args, env.get('dark_root_dir')),
        'calculator': lambda args, env: calculator(args, env.get('dark_root_dir')),
        'version': lambda args, env: version(args, env.get('dark_root_dir')),
        'docs': lambda args, env: docs(args, env.get('dark_root_dir')),
        'telegram': lambda args, env: telegram(args, env.get('dark_root_dir')),
    },
    'file': {
        'open': native_file_open,
        'read': native_file_read,
        'write': native_file_write,
        'close': native_file_close,
        'readline': native_file_readline,
        'readlines': native_file_readlines,
        'seek': native_file_seek,
    },
    
    'color': {
        'rgb': rgb_color,
        'rgba': rgba_color,
        'hex': hex_color,
        'hsl': hsl_color,
        'red': lambda args: color(args, 'red'),
        'green': lambda args: color(args, 'green'),
        'blue': lambda args: color(args, 'blue'),
        'yellow': lambda args: color(args, 'yellow'),
        'cyan': lambda args: color(args, 'cyan'),
        'magenta': lambda args: color(args, 'magenta'),
        'white': lambda args: color(args, 'white'),
        'black': lambda args: color(args, 'black'),
        'orange': lambda args: color(args, 'orange'),
        'purple': lambda args: color(args, 'purple'),
        'pink': lambda args: color(args, 'pink'),
        'brown': lambda args: color(args, 'brown'),
        'gray': lambda args: color(args, 'gray'),
        'light_gray': lambda args: color(args, 'light_gray'),
        'dark_gray': lambda args: color(args, 'dark_gray'),
        'light_blue': lambda args: color(args, 'light_blue'),
        'light_green': lambda args: color(args, 'light_green'),
        'light_cyan': lambda args: color(args, 'light_cyan'),
        'light_red': lambda args: color(args, 'light_red'),
        'light_magenta': lambda args: color(args, 'light_magenta'),
        'dark_red': lambda args: color(args, 'dark_red'),
        'dark_green': lambda args: color(args, 'dark_green'),
        'dark_blue': lambda args: color(args, 'dark_blue'),
        'dark_yellow': lambda args: color(args, 'dark_yellow'),
        'dark_cyan': lambda args: color(args, 'dark_cyan'),
        'dark_magenta': lambda args: color(args, 'dark_magenta'),
        'dark_white': lambda args: color(args, 'dark_white'),
        'dark_black': lambda args: color(args, 'dark_black'),
        'dark_orange': lambda args: color(args, 'dark_orange'),
        'dark_purple': lambda args: color(args, 'dark_purple'), 
        'dark_pink': lambda args: color(args, 'dark_pink'),
        'dark_brown': lambda args: color(args, 'dark_brown'),
        'light_gray': lambda args: color(args, 'light_gray'),
    },
    'docs': {
        'create': native_docs_create,
    },
    'weather': {
        'initialization': _weather_initialization,
        'get_weather': _weather_get_weather,
    }
}
