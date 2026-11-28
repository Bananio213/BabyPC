# BabyPC

Чибик для семьи. Персонажи гуляют по рабочему столу Windows, реагируют на курсор и могут садиться на окна. В комплект входят первый персонаж, Настя и Лиза.

## Запуск на Windows

Скачайте `BabyPC-Windows-x64.zip` из [последнего релиза](https://github.com/Bananio213/BabyPC/releases/latest). Распакуйте архив целиком и запустите `BabbyPC.exe` из полученной папки.

## Разработка

Чтобы получить рабочую копию проекта, установите Git for Windows с компонентом Git LFS и выполните в PowerShell:

```powershell
git lfs install
git clone https://github.com/Bananio213/BabyPC.git
Set-Location BabyPC
git lfs pull
.\BabbyPC.exe
```

Приложение использует папки `_internal` и `characters` рядом с `BabbyPC.exe`. Git LFS загружает крупные файлы среды Qt, необходимые для полного комплекта.

В `app/` находятся расширения движка, в `tools/` — сборщик и инструменты подготовки ресурсов. Движок поставляется внутри EXE. Для сборки расширений используется базовый файл `verification/BabbyPC.exe.before-reactions`.

Порядок сборки, зависимости и команды проверки приведены в [карте проекта](docs/project-map.md).
