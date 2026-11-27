# AI Agent Router

Локальная команда для маршрутизации задач в разрешённых Git-проектах. Один экземпляр роутера принимает абсолютный путь проекта в `--workspace` и возвращает JSON с решением и его причиной.

## Запуск

Нужны Git, uv и Python 3.12 или новее. Из каталога роутера:

```powershell
uv venv --python 3.12
uv pip install -e '.[dev]'
```

Скопируйте `config/routing.example.yaml` в `%LOCALAPPDATA%\ai-agent-router\router.yaml` или передайте собственный файл через `--config`. Укажите абсолютные пути к корням разрешённых Git-репозиториев. Саму команду можно вызвать из любого рабочего каталога по абсолютному пути к `.venv\Scripts\router.exe`.

```powershell
$router = 'C:\claude_code_projects\ai_agent_router\.venv\Scripts\router.exe'
& $router route --workspace 'C:\projects\demo-python' --session demo --task 'Исправить опечатку в сообщении'
& $router status --workspace 'C:\projects\demo-python' --session demo
```

`diagnose` проверяет workspace и выводит профиль. `benchmark --cases <path>` принимает JSONL с полями `task` и `expected` и возвращает число совпадений. `--diagnose-only` и правила высокого риска имеют приоритет. Маршруты `local` и `codex` на этом этапе являются рекомендациями.

```powershell
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\ruff.exe check src tests
```
