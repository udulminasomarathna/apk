
[app]
title = Kivy AI Chat
package.name = kivyaichat
package.domain = org.openai
source.dir = .
source.include_exts = py,png,jpg,jpeg,webp,kv,json,ttf,otf,md
version = 1.0.0

requirements = python3,kivy==2.3.1,groq,plyer

orientation = portrait
fullscreen = 1
android.permissions = INTERNET,READ_EXTERNAL_STORAGE,READ_MEDIA_IMAGES,WRITE_EXTERNAL_STORAGE
android.api = 34
android.minapi = 24
android.ndk = 25b
android.archs = arm64-v8a,armeabi-v7a
android.gradle_dependencies =
android.allow_backup = True
android.private_storage = True

[buildozer]
log_level = 2
