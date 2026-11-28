# ps32java

Консольный конвертер миров **Minecraft PS3 Legacy Console Edition → Java Edition**.
Windows 11, Python 3.11+, только стандартная библиотека.

## Запуск

```
run.bat
run.bat --save "D:\saves\NPEB01899" --out "D:\out\MyWorld" --analyze --convert --verify
run.bat --out "D:\out\MyWorld" --verify
```

Меню:

```
PS32JAVA
PS3 TO JAVA EDITION

[1] Select PS3 save
[2] Analyze save
[3] Select output directory
[4] Select Java target version
[5] Convert world
[6] Verify converted world
[7] Exit
```

Сохранение можно указать как ZIP, папку с `GAMEDATA` или сам файл `GAMEDATA`.
Логи пишутся в `logs/`, итоговый отчёт конвертации в `<вывод>/ps32java_report.json`.

## Что поддерживается

- Контейнер GAMEDATA (PS3), миры Overworld, Nether и End
- Чанки Tile Storage v8, v9, v10, v11
- Старые NBT-чанки высотой 128 и 256
- Сущности, TileEntities, инвентари
- Java 1.7.10, 1.8.9, 1.12.2

## Ограничения

- Чанки v12 (TU69–75) не поддерживаются и пропускаются с сообщением об ошибке
- Java 1.13+ не поддерживается
- Игроки и карты не конвертируются
- Проверено только на синтетических данных, не на реальных сохранениях

## Гарантии

- Исходное сохранение не изменяется
- Нечитаемые чанки пропускаются и перечисляются, пустые чанки не создаются
- Потери данных выводятся в консоль, лог и отчёт
- После сбоя повторный запуск продолжает с последнего готового региона

## Тесты

```
python -m unittest discover -s tests -t .
```

## Лицензии источников

См. [NOTICE.md](NOTICE.md).

---

Программа сделана при помощи Claude Sonnet 5.5.
