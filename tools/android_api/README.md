# Android API metadata for plugins

`Telegram/SourceFiles/extera/python/android_api_db.json.gz` lets exteraGram
plugins reflect over Telegram-Android classes on the desktop
(`getClass().getDeclaredMethods()`, `getSuperclass()`, `_java_name`,
nested listener interfaces, static constants such as
`CubicBezierInterpolator.EASE_OUT`). It holds class names, superclasses,
interfaces, method and field signatures, and literal static initialisers.
It contains no code.

Regenerate it after a Telegram/exteraGram update:

```
git clone --depth 1 --filter=blob:none --sparse https://github.com/exteraSquad/exteraGram.git eg
git -C eg sparse-checkout set TMessagesProj/src/main/java
git clone --depth 1 --filter=blob:none --sparse https://github.com/DrKLO/Telegram.git tg
git -C tg sparse-checkout set TMessagesProj/src/main/java
python -I tools/android_api/build_android_api_db.py \
    Telegram/SourceFiles/extera/python/android_api_db.json.gz \
    eg/TMessagesProj/src/main/java tg/TMessagesProj/src/main/java
```

The parser only reads declarations; it never compiles or runs the sources.
Android framework classes (View hierarchy, animator and listener
interfaces) are described by hand in `android_api.py`.
