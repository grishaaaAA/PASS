#!/bin/bash
# AUTODISP: страница выбора между автобусами и трамваями. Двойной клик в Finder - свежая версия из GitHub, сервер, браузер.
cd "$(dirname "$0")"
command -v git >/dev/null && git pull --ff-only
python3 autodisp.py
echo
echo "Сервер остановлен. Если выше ошибка - пришлите её текст."
read -r -p "Нажмите Enter, чтобы закрыть окно"
