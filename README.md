# Ilmdosh

Magistrantlar uchun Telegram bot: dissertatsiya rasmiylashtirishini tekshirish va ish rejasini tuzishga yordam.
Qoidalar: [.cursor/rules/ilmdosh.mdc](.cursor/rules/ilmdosh.mdc). Tuzilma: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Ishga tushirish (PowerShell)

Docker Desktop ishlab turgan bo'lishi kerak.

```powershell
Copy-Item .env.example .env
notepad .env                        # bo'sh qiymatlarni to'ldiring
docker compose up -d --build --wait
Invoke-RestMethod http://localhost:8000/health
```

Majburiy qiymat bo'sh qolsa, xatoda uning nomi ko'rsatiladi. `BOT_TOKEN` ni @BotFather beradi.

## Kundalik buyruqlar

| Vazifa | Buyruq |
|---|---|
| Holat | `docker compose ps` |
| Loglar | `docker compose logs -f api bot worker` |
| Testlar | `docker compose run --rm --build test` |
| Kod uslubi | `docker compose run --rm --build test ruff check --no-cache .` |
| Migratsiyani qo'llash | `docker compose run --rm --build migrate` |
| Shablon yuklash | `docker compose run --rm --build migrate python -m app.load_template templates/<fayl>.yaml` |
| To'xtatish | `docker compose down` |

Shablon qoralama bo'lib saqlanadi. Qiymatlarni rasmiy hujjat bilan solishtirib, `source_date` ni to'ldirgach, buyruq oxiriga `--approve` qo'shing.
Fayl nomi: `<otm>.<til>.yaml`, til: `uz-latn`, `uz-cyrl`, `ru`, `kaa` yoki `en`.

`USE_DRAFT_TEMPLATES=true` bo'lsa, OTM shabloni tasdiqlanmaguncha qoralamasi ishlatiladi va talabaga natija dastlabki ekani aytiladi.
`templates/umumiy.*.yaml` OTMi yo'q talabalar uchun. Ular hech bir OTM talabi emas, shuning uchun `--approve` qilinmaydi.

`ADMIN_TELEGRAM_ID` ga o'z raqamli ID'ingizni yozsangiz, yangi OTM so'rovlari botdan sizga keladi. `.env` o'zgargach: `docker compose up -d --wait`.

## Javoblar statistikasi

Hisobot ostidagi ikki savolga javoblar, har bir talaba bir marta sanaladi:

```powershell
docker compose exec postgres psql -U ilmdosh -c "SELECT count(DISTINCT user_id) AS javob_bergan, count(DISTINCT user_id) FILTER (WHERE useful) AS foydali, count(DISTINCT user_id) FILTER (WHERE would_buy) AS olardi FROM feedback"
docker compose exec postgres psql -U ilmdosh -c "SELECT id, university_name, file_key IS NOT NULL AS hujjat_bor, created_at FROM template_requests ORDER BY id"
```

## Namunalarni tekshirish

DOCX fayllarni `tests/samples/` ga soling (git'ga tushmaydi) va PowerShell'da yurgizing:

```powershell
docker compose run --rm --no-deps -v "${PWD}/tests/samples:/srv/tests/samples" migrate python -m app.check_samples tests/samples --template templates/osiyo-xalqaro-universiteti.uz-latn.yaml
```

PDF hisobotlar `tests/samples/reports/` da paydo bo'ladi. Buyruq oxiriga `--fix` qo'shilsa, tuzatilgan nusxa va o'zgarishlar hisoboti `tests/samples/fixed/` ga yoziladi, asl fayl o'zgarmaydi. Fayllar kompyuterdan chiqmaydi, ekranga ularning matni chiqmaydi.

MinIO konsoli: http://localhost:9001 (login va parol: `S3_ACCESS_KEY`, `S3_SECRET_KEY`).

`docker compose down -v` baza va fayllarni ham o'chiradi.
