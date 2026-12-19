# Server qo'llanmasi

Buyruqlar serverda, loyiha papkasida bajariladi. Namunadagi `bot.example.uz` o'rniga o'z domeningizni yozing.

## 1. Server

- Linux (Ubuntu 24.04 yoki Debian 13), Docker Engine va Compose 2.24 yoki yangiroq.
- Kamida 4 protsessor, 8 GB xotira, 40 GB disk. Sinovda 20 ta 100 betlik fayl 16 protsessorda 19 soniyada, 2 protsessorda 31 soniyada tayyor bo'lgan. Eng band paytda `engine` 660 MB xotira olgan; rasmi ko'p ishlar ko'proq oladi, cheklov 4 GB.
- Tashqaridan faqat 22, 80 va 443 portlar ochiq bo'lsin.
- Domenning A yozuvi server manziliga qaratilgan bo'lsin. Caddy HTTPS sertifikatini o'zi oladi va yangilaydi. Serverda IPv6 sozlanmagan bo'lsa, AAAA yozuvini qo'shmang.

Server qayerda turishi (O'zbekiston yoki chet el) va maxfiylik siyosatini haqiqiy talabalar kelishidan oldin yurist ko'rsin.

## 2. Birinchi ishga tushirish

```bash
git clone <manzil> ilmdosh && cd ilmdosh
cp .env.example .env && chmod 600 .env
docker run --rm python:3.12-slim python -c "import secrets; print(secrets.token_hex(32))"   # har kalit uchun alohida
nano .env
```

`.env` da serverga xos qiymatlar:

| Qiymat | Nima yoziladi |
|---|---|
| `COMPOSE_FILE` | `docker-compose.yml:docker-compose.prod.yml` (boshidagi `#` olib tashlanadi) |
| `DOMAIN` | `bot.example.uz`, `https://` siz |
| `WEBHOOK_SECRET` | tasodifiy qiymat |
| `ENCRYPTION_KEY` | tasodifiy qiymat, 64 belgi |
| `SENTRY_DSN` | ixtiyoriy, Sentry loyihasidan |

**`ENCRYPTION_KEY` nusxasini serverdan tashqarida, parol menejerida saqlang.** U yo'qolsa, fayllar ham, zaxira ham ochilmaydi. Uni almashtirib bo'lmaydi.

```bash
docker compose up -d --build --wait
curl https://bot.example.uz/health
docker compose run --rm migrate python -m app.load_template templates/<fayl>.yaml
docker compose exec api python -m app.create_admin <login> --role admin
```

Bitta bot tokeni bilan faqat bitta joyda ishlang. Server ishga tushgach, kompyuterdagi botni to'xtating (`docker compose stop bot`), aks holda u serverdagi manzilni o'chirib qo'yadi.

Click va Payme kabinetiga kiritiladigan manzillar: [README](../README.md#tolov).

## 3. Kunlik nazorat

| Nima | Qanday |
|---|---|
| Holat | `docker compose ps`, hamma xizmat `healthy` bo'lsin |
| Tashqi nazorat | Istalgan uptime xizmatiga `https://bot.example.uz/health` ni qo'shing. Server butunlay o'chsa, Sentry xabar bermaydi |
| Telegram xabari | `ADMIN_TELEGRAM_ID` yozilgan bo'lsa, qaysidir qism 2-3 daqiqa ishlamasa, bot sizga yozadi, tiklangach ham aytadi. Botning o'zi o'chsa, buni faqat tashqi nazorat sezadi |
| Shikoyatlar | Panel, "Natijadan shikoyatlar" |
| Loglar | `docker compose logs --since 1h api bot worker engine backup` |
| Zaxira | `docker compose ps backup`: 26 soatdan beri nusxa bo'lmasa, `unhealthy` |
| Disk | `df -h`, `docker system df` |

Har xizmat logi 50 MB dan oshmaydi. Logda va Sentry'da dissertatsiya matni bo'lmaydi.

## 4. Zaxira

`backup` xizmati har kecha soat 3:00 da (Toshkent) bazadan shifrlangan nusxa oladi va uni vaqtinchalik bazaga tiklab, qatorlar sonini solishtiradi. 14 kunlik nusxalar saqlanadi.

```bash
docker compose exec backup python -m app.backup list
docker compose exec backup python -m app.backup now
docker compose exec backup python -m app.backup check          # oxirgi nusxani tiklab ko'radi, bazaga tegmaydi
```

**Nusxalar shu serverning o'zida turadi.** Server yo'qolsa, ular ham yo'qoladi. Shuning uchun haftada kamida bir marta boshqa joyga ko'chiring (ular shifrlangan):

```bash
docker compose cp backup:/backups ./backups-copy
```

Talabalar fayllari zaxiraga kirmaydi: ular 14 kunda o'chadi. `.env` ham kirmaydi, uni alohida saqlang.

## 5. Zaxiradan tiklash

```bash
docker compose stop caddy api bot worker
docker compose exec backup python -m app.backup list
docker compose exec backup python -m app.backup restore <fayl> --yes
docker compose up -d --wait
```

Nusxa avval yangi bazaga yoziladi va tekshiriladi. Xato chiqsa, eski baza o'zgarmaydi. Eski baza `ilmdosh_old_...` nomi bilan qoladi. Hammasi joyida bo'lgach, uni o'chiring, unda shaxsiy ma'lumot bor:

```bash
docker compose exec postgres dropdb -U ilmdosh <ilmdosh_old_...>
```

Nusxadan keyingi to'lovlar bazada bo'lmaydi. Ularni Click va Payme kabinetidagi ro'yxat bilan solishtiring.

**Yangi serverda tiklash.** 2-bo'limni eski `.env` bilan bajaring, keyin nusxani ko'chiring va yuqoridagi tiklashni bajaring:

```bash
docker compose cp ./backups-copy/<fayl> backup:/backups/<fayl>
```

Fayl nomini o'zgartirmang, aks holda u ochilmaydi. Talabalar fayllari bo'lmagani uchun ular ishini qayta yuboradi.

## 6. Yangilash

```bash
docker compose exec backup python -m app.backup now
git tag oldingi-$(date +%F)
docker compose exec postgres psql -U ilmdosh -Atc "SELECT version_num FROM alembic_version"   # yozib qo'ying
git pull
docker compose up -d --build --wait
curl https://bot.example.uz/health
```

Uzilish odatda bir daqiqadan kam. Navbatdagi ishlar yo'qolmaydi.

Shifrlashdan oldingi versiyadan (0006 va undan eski) o'tishda bir marta:

```bash
docker compose stop api bot worker
docker compose run --rm migrate
docker compose run --rm migrate python -m app.encrypt_stored
docker compose up -d --wait
```

## 7. Orqaga qaytarish

Baza versiyasi o'zgarmagan bo'lsa:

```bash
git checkout oldingi-<sana>
docker compose up -d --build --wait
```

Baza versiyasi o'zgargan bo'lsa, eski dastur yangi bazani tanimaydi. Avval to'xtatib, yangilashdan oldingi nusxani tiklang (5-bo'limdagi `stop` va `restore`), keyin yuqoridagi ikki buyruqni bering.

## 8. Muammolar

| Belgi | Nima qilish kerak |
|---|---|
| Bot javob bermayapti | `docker compose logs --since 10m bot caddy`. Telegram nima deyotgani: `getWebhookInfo` (buyruq pastda) |
| Sertifikat olinmadi | Domen server manziliga qarab turibdimi, 80 va 443 portlar ochiqmi: `docker compose logs caddy` |
| `/health` da `worker` yoki `engine` xato | `docker compose ps worker engine`, `docker compose logs --since 10m worker engine`, keyin `docker compose up -d --wait worker engine` |
| Tekshiruvlar kutib qolyapti | `docker compose ps worker engine`, `docker stats`. Protsessor va xotira yetarli bo'lsa, `.env` da `WORKER_JOBS` va `ENGINE_MEMORY` ni oshiring |
| `DecryptionError` | `ENCRYPTION_KEY` boshqa yoki fayl shifrlanmagan (6-bo'lim) |
| Payme 403 oladi | Serverda kelgan manzil o'zgarib qolgan (proksi yoki CDN orqali). Domen serverga to'g'ridan-to'g'ri qarasin |
| Bot tokeni oshkor bo'ldi | @BotFather'da yangi token oling, `.env` ga yozing, `docker compose up -d --wait` |

```bash
docker compose exec bot python -c "import os,urllib.request as u; print(u.urlopen('https://api.telegram.org/bot'+os.environ['BOT_TOKEN']+'/getWebhookInfo').read().decode())"
```

## 9. Yuklama sinovi

Alohida loyihada bajariladi, haqiqiy ma'lumotga tegmaydi. Server band bo'lmagan paytda yurgizing:

```bash
docker compose -p ilmdosh-load --profile test build
docker compose -p ilmdosh-load -f docker-compose.yml up -d --wait worker
docker compose -p ilmdosh-load -f docker-compose.yml run --rm test python -m tests.load_test --files 20 --pages 100
docker compose -p ilmdosh-load -f docker-compose.yml down -v
```
