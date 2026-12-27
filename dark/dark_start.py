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
import sys
import io
import os
import shutil
import pickle
import re
import configparser

def _bundle_hints():
    """Никогда не вызывается. Нужна только сборке Nuitka (--standalone): она
    находит модули для упаковки по статическим импортам, в том числе внутри
    функций. Эти модули нужны релизу для --compile, для python.exec и для
    Python-расширений. Раньше они импортировались на верхнем уровне и
    загружались при каждом запуске скрипта (requests один давал ~170 мс).
    Теперь они упаковываются, но загружаются только по требованию."""
    import requests
    import DarkCustom
    import nuitka
    try:
        import tkinter
        from tkinter import ttk
        import queue
        import threading
        import itertools
        import sqlite3
        import socket
        import ssl
        import json
        import xml.etree.ElementTree
        import multiprocessing
    except ImportError:
        pass

from dark_code import data
from dark_code.dark_lang import Parser, lex, run, DarkRuntimeError, StaticAnalyzer
from dark_code.dark_exceptions import translate_syntax_error_message
from dark_code.dark_warnings import find_warnings

FROZEN_SCRIPT_CONTENT = None

def check_script(file_name):
    """
    Запускает скрипт в режиме проверки синтаксиса (линтера).
    Не исполняет код, а только ищет синтаксические ошибки.
    Выводит ошибки в stderr в формате, понятном для VS Code.
    """
    try:
        try:
            if not os.path.exists(file_name):
                print(f"Ошибка: Файл не найден: {os.path.abspath(file_name)}", file=sys.stderr)
                sys.exit(1)

            with open(file_name, 'r', encoding='utf-8') as f:
                src = f.read()
        except Exception as e:
            print(f"Произошла непредвиденная ошибка: {e}")

        use_with_python = False
        if src.lstrip().startswith('#!USE_WITH_PYTHON'):
            use_with_python = True

        tokens = lex(src)
        lex_errors_found = False
        for token in tokens:
            if token.type == 'ERROR':
                print(f"Лексическая ошибка в файле {os.path.abspath(file_name)}:{token.line}:{token.col}: {token.value}", file=sys.stderr)
                lex_errors_found = True

        if lex_errors_found:
            sys.exit(1)

        parser = Parser(tokens)
        ast = parser.parse()

        if parser.errors:
            for e in parser.errors:
                translated_message = translate_syntax_error_message(e.message)
                print(f"Синтаксическая ошибка в файле {os.path.abspath(file_name)}:{e.line}:{e.column}: {translated_message}", file=sys.stderr)
            sys.exit(1)
        for line, message in find_warnings(ast):
            print(f"Предупреждение в файле {os.path.abspath(file_name)}:{line}:1: {message}", file=sys.stderr)

        analyzer = StaticAnalyzer()
        semantic_errors = analyzer.analyze(ast, os.path.abspath(file_name), use_with_python=use_with_python)
        if semantic_errors:
            for e in semantic_errors:
                print(f"Семантическая ошибка в файле {os.path.abspath(e['file'])}:{e['line']}:1: {e['message']}", file=sys.stderr)
            sys.exit(1)

        sys.exit(0)
    except Exception as e:
        print(f"Неожиданная ошибка анализа в файле {os.path.abspath(file_name)}:1:1: {e}", file=sys.stderr)
        sys.exit(1)



IS_FROZEN = getattr(sys, 'frozen', False)

if IS_FROZEN:
    DARK_ROOT_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    DARK_ROOT_DIR = os.path.dirname(os.path.abspath(__file__))


def create_denv(env_name):
    """
    Создает виртуальное окружение 'denv' для Dark.
    """
    if os.path.exists(env_name):
        print(f"Ошибка: Директория '{env_name}' уже существует.", file=sys.stderr)
        sys.exit(1)

    print(f"Создание виртуального окружения в '{os.path.abspath(env_name)}'...")

    try:
        bin_dir = os.path.join(env_name, 'bin')
        extensions_dir = os.path.join(env_name, 'dark_extensions')

        os.makedirs(bin_dir)
        os.makedirs(extensions_dir)

        target_executable_name = 'dark.exe' if sys.platform == 'win32' else 'dark'
        if sys.platform == 'win32':
            release_dir = os.path.dirname(sys.executable)
            files = os.listdir(release_dir)
            for item in files:
                src = os.path.join(release_dir, item)
                dst = os.path.join(bin_dir, item)
                if os.path.isdir(src):
                    shutil.copytree(src, dst)
                else:
                    if item == 'dark_start.exe':
                        dst = os.path.join(bin_dir, target_executable_name)
                    shutil.copy(src, dst)
        else:
            release_dir = os.path.dirname(sys.executable)
            files = os.listdir(release_dir)
            for item in files:
                src = os.path.join(release_dir, item)
                dst = os.path.join(bin_dir, item)
                if os.path.isdir(src):
                    shutil.copytree(src, dst)
                else:
                    if item == 'dark':
                        dst = os.path.join(bin_dir, target_executable_name)
                    shutil.copy(src, dst)


        import datetime
        from datetime import timezone

        creation_time = datetime.datetime.now(timezone.utc).isoformat()

        denv_cfg_content = f"""[denv]
dark_version = {data.__version__}
denv_root = {os.path.abspath(bin_dir)}
created_at = {creation_time}

[project]
script = script.dark
"""

        with open(os.path.join(env_name, 'denv.cfg'), 'w') as f:
            f.write(denv_cfg_content.strip())

        script_dark = """#!nocache
println("Hello, Dark!")
"""
        with open(os.path.join('script.dark'), 'w') as f:
            f.write(script_dark.strip())


        activate_script_content = f"""
#!/bin/sh
export DARK_ENV="{os.path.abspath(env_name)}"

_OLD_PS1="$PS1"
export PS1="({os.path.basename(env_name)}) $PS1"

_OLD_PATH="$PATH"
export PATH="{os.path.abspath(bin_dir)}:$PATH"

deactivate() {{
    export PS1="$_OLD_PS1"
    unset _OLD_PS1
    export PATH="$_OLD_PATH"
    unset _OLD_PATH
    unset DARK_ENV
    unset -f deactivate
}}
"""
        with open(os.path.join(bin_dir, 'activate'), 'w', encoding='utf-8') as f:
            f.write(activate_script_content.strip())

        activate_ps1_content = f"""
function global:deactivate {{
    $env:PS1 = $env:_OLD_PS1
    Remove-Item Env:_OLD_PS1
    $env:PATH = $env:_OLD_PATH
    Remove-Item Env:_OLD_PATH
    Remove-Item Env:DARK_ENV
    Remove-Item function:deactivate
}}

$env:_OLD_PS1 = $env:PS1
$env:DARK_ENV = "{os.path.abspath(env_name)}"
$env:PS1 = "({os.path.basename(env_name)}) " + $env:PS1
$env:_OLD_PATH = $env:PATH
$env:PATH = "{os.path.abspath(bin_dir)};" + $env:PATH
"""
        with open(os.path.join(bin_dir, 'activate.ps1'), 'w', encoding='utf-8') as f:
            f.write(activate_ps1_content.strip())

        print(f"Виртуальное окружение '{env_name}' успешно создано.")
        print("\nЧтобы активировать его, используйте:")
        print(f"  source ./{os.path.join(env_name, 'bin', 'activate')}")

    except Exception as e:
        print(f"Произошла ошибка при создании окружения: {e}", file=sys.stderr)
        sys.exit(1)


def execute_dark_code(code, source_name, use_cache=True, cache_dir="__darkcache__", USE_WITH_PYTHON=False, USE_TKINTER=True, NOT_OUTPUT_DEVN=False):
    """
    Выполняет код Dark из строки, управляя кэшированием и ошибками.
    """
    ast = None
    nocache = not use_cache

    lines = code.split('\n')
    
    i = 0
    while i < len(lines) and lines[i].startswith('#!'):
        first_line = lines[i]
        if first_line.startswith('#!nocache'):
            use_cache = False
            nocache = True
        elif first_line.startswith('#!cachedir "') or first_line.startswith("#!cachedir '"):
            if first_line.startswith("#!cachedir '"):
                cache_dir = first_line.split("'")[1]
            else:
                cache_dir = first_line.split('"')[1]
        elif first_line.startswith('#!USE_WITH_PYTHON'):
            USE_WITH_PYTHON = True
        elif first_line.startswith('#!notkinter'):
            USE_TKINTER = False
        elif first_line.startswith('#!NOT_OUTPUT_DEVN'):
            NOT_OUTPUT_DEVN = True
        i += 1
    
    filtered_lines = [line for line in lines]
    filtered_code = '\n'.join(filtered_lines)
    
    is_real_file = os.path.exists(source_name)
    if not nocache and is_real_file:
        base_name = os.path.basename(source_name)
        cache_file_path = os.path.join(os.path.dirname(source_name), cache_dir, base_name + 'c')
        if os.path.exists(cache_file_path) and os.path.getmtime(source_name) < os.path.getmtime(cache_file_path):
            try:
                with open(cache_file_path, 'rb') as f:
                    ast = pickle.load(f)
            except Exception:
                ast = None

    if ast is None:
        tokens = lex(filtered_code)
        parser = Parser(tokens)
        ast = parser.parse()
        if parser.errors:
            first_error = parser.errors[0]
            first_error.filename = os.path.abspath(source_name)
            print(first_error, file=sys.stderr)
            sys.exit(1)

        if not nocache and is_real_file:
            full_cache_dir = os.path.join(os.path.dirname(source_name), cache_dir)
            os.makedirs(full_cache_dir, exist_ok=True)
            cache_file_path = os.path.join(full_cache_dir, os.path.basename(source_name) + 'c')
            with open(cache_file_path, 'wb') as f:
                pickle.dump(ast, f)

    script_dir = os.path.dirname(os.path.abspath(source_name)) if is_real_file else '.'
    
    denv_path = os.environ.get('DARK_ENV')
    if denv_path:
        if not NOT_OUTPUT_DEVN:
            print(f"--- Запуск в окружении denv: {denv_path} ---")

    run(ast, source_name=source_name, script_dir=script_dir, use_with_python=USE_WITH_PYTHON, use_tkinter=USE_TKINTER, denv_path=denv_path, dark_root_dir=DARK_ROOT_DIR)

def run_script(file_name):
    """
    Читает файл и запускает его выполнение.
    """
    try:
        with open(file_name, 'r', encoding='utf-8') as f:
            code = f.read()
        execute_dark_code(code, file_name, use_cache=True)
    except FileNotFoundError as e:
        print(f"Ошибка выполнения: Файл '{file_name}' не найден.")
    except KeyboardInterrupt:
        print("Исполнение прервано пользователем.")
    except PermissionError as e:
        print(f"Ошибка выполнения: Недостаточно прав для доступа к файлу '{e.filename}'.")
    except DarkRuntimeError as e:
        e.filename = os.path.abspath(file_name)
        print(e)


def main():
    """
    Главная функция. Разбирает аргументы и вызывает нужный режим.
    """
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')

    if len(sys.argv) == 2 and sys.argv[1] == 'run':
        denv_path = os.environ.get('DARK_ENV')
        if not denv_path:
            print("Ошибка: Команда 'run' может быть использована только внутри активированного окружения 'denv'.", file=sys.stderr)
            sys.exit(1)

        config_path = os.path.join(denv_path, 'denv.cfg')
        if not os.path.exists(config_path):
            print(f"Ошибка: Файл конфигурации 'denv.cfg' не найден в '{denv_path}'.", file=sys.stderr)
            sys.exit(1)

        config = configparser.ConfigParser()
        config.read(config_path)

        if 'project' in config and 'script' in config['project']:
            script_name = config['project']['script']
            script_path = os.path.join(denv_path, '..', script_name) 
            run_script(script_path)
            sys.exit(0)
        else:
            print("Ошибка: Запись 'script' не найдена в секции [project] файла 'denv.cfg'.", file=sys.stderr)
            sys.exit(1)

    base_dir = os.path.dirname(os.path.abspath(__file__))

    if len(sys.argv) < 2:
        default_script = os.path.join(base_dir, "script.dark")
        if os.path.exists(default_script):
            run_script(default_script)
            sys.exit(0)
        else:
            print(f"Ошибка: Не указан файл для запуска или проверки.", file=sys.stderr)
            sys.exit(1)

    mode = 'run'
    file_arg_index = 1

    if sys.argv[1].startswith('--'):
        if sys.argv[1] == '--check':
            mode = 'check'
            file_arg_index = 2
        elif sys.argv[1] == '--parser':
            mode = 'parser'
            file_arg_index = 2
        elif sys.argv[1] == '--compile':
            mode = 'compile'
            file_arg_index = 2
        elif sys.argv[1] == '--denv':
            mode = 'denv'
            file_arg_index = 2
        elif sys.argv[1] == '--version':
            print(data.__version__)
            sys.exit(0)
        elif sys.argv[1] == '--dpm':
            from dark_code.dark_dpm import DarkPackageManager
            dpm = DarkPackageManager(sys.argv[2:])
            dpm.run()
            sys.exit(0)
        elif sys.argv[1] == '--repl':
            from dark_code.dark_repl import DarkREPL
            denv_path = os.environ.get('DARK_ENV')
            repl = DarkREPL(DARK_ROOT_DIR, denv_path)
            repl.start()
            sys.exit(0)
        elif sys.argv[1] == '--time':
            import time
            start_time = time.perf_counter()
            run_script(sys.argv[2])
            end_time = time.perf_counter()
            print(f"\nВремя выполнения: {end_time - start_time:.4f} секунд")
            sys.exit(0)

        elif sys.argv[1] == '--help':
            print("Использование: dark [опции] [файл]")
            print("Опции:")
            print("  [файл]     Запустить указанный файл Dark.")
            print("  --check    Проверить синтаксис и семантику файла без выполнения.")
            print("  --compile  Скомпилировать файл Dark в исполняемый файл.(В разработке)")
            print("  --denv     Создать виртуальное окружение 'denv'.")
            print("  --parser   Вывести токены и AST (для отладки парсера).")
            print("  --version  Показать версию Dark.")
            print("  --help     Показать это сообщение.")
            print("  --repl     Запустить интерактивную консоль Dark.")
            print("  --dpm      Запустить менеджер пакетов Dark.(Только в окружении denv)")
            print("  run        Запустить файл указанный в секции [project] файла 'denv.cfg'.(только в окружении denv)")
            sys.exit(0)
        else:
            print(f"Неизвестный флаг: {sys.argv[1]}", file=sys.stderr)
            sys.exit(1)   
    if len(sys.argv) <= file_arg_index:
        default_script = os.path.join(base_dir, "script.dark")
        if os.path.exists(default_script):
            file_to_process = default_script
        else:
            print(f"Ошибка: Не указан файл для режима '{mode}'.", file=sys.stderr)
            sys.exit(1)
    else:
        candidate = sys.argv[file_arg_index]
        if candidate.startswith('--'):
            default_script = os.path.join(base_dir, "script.dark")
            if os.path.exists(default_script):
                file_to_process = default_script
            else:
                print(f"Ошибка: Не указан файл для режима '{mode}'.", file=sys.stderr)
                sys.exit(1)
        else:
            file_to_process = candidate

    if not os.path.isabs(file_to_process):
        file_to_process = os.path.join(os.getcwd(), file_to_process)

    if mode == 'check':
        check_script(file_to_process)
    elif mode == 'compile': 
        from dark_code.compiler.run import start_compilation
        print(f"Начало компиляции файла: {file_to_process}", flush=True)
        out_dir = None
        nuitka_flag = True
        nuitka_args = None
        for i, a in enumerate(sys.argv):
            if a == '--out' and i + 1 < len(sys.argv):
                out_dir = sys.argv[i + 1]
            elif a.startswith('--out='):
                out_dir = a.split('=', 1)[1]
            elif a == '--nonuitka':
                nuitka_flag = False
            elif a.startswith('--nuitka-args='):
                nuitka_args = a.split('=', 1)[1]
            elif a == '--nuitka-args' and i + 1 < len(sys.argv):
                nuitka_args = sys.argv[i + 1]

        if not start_compilation(file_to_process, os.getcwd(), out_dir=out_dir, nuitka=nuitka_flag, nuitka_args=nuitka_args):
            print("Компиляция завершилась с ошибкой.", file=sys.stderr)
            sys.exit(1)
        sys.exit(0)
    elif mode == 'denv':
        create_denv(file_to_process)
    elif mode == 'parser':
        with open(file_to_process, 'r', encoding='utf-8') as f:
            src = f.read()
        tokens = lex(src)

        processed_tokens = []
        KEYWORDS_AS_ID = {'TYPE'}
        for i, token in enumerate(tokens):
            if token.type in KEYWORDS_AS_ID and i > 0 and tokens[i-1].type == 'DOT':
                token.type = 'ID'
            processed_tokens.append(token)

        for token in processed_tokens:
            print(token)
    else:
        if mode == 'run':
            run_script(file_to_process)

if __name__ == "__main__":
    main()