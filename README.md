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

## To'lov

Narx va muddatlar `tariffs.yaml` da, kalitlar faqat `.env` da. O'zgartirgach: `docker compose up -d --build --wait`.

| `.env` qiymati | Qayerdan olinadi |
|---|---|
| `CLICK_SERVICE_ID`, `CLICK_MERCHANT_ID`, `CLICK_SECRET_KEY` | Click bilan shartnoma, merchant kabineti |
| `PAYME_MERCHANT_ID`, `PAYME_KEY` | Payme Business kabineti, kassa sozlamalari (sinovda `TEST_KEY`) |
| `PAYME_LOGIN` | Hujjatda yozilmagan, Payme texnik mutaxassisidan so'raladi |

Uchala qiymati to'ldirilmagan provayder o'chiq turadi. `PAYMENT_TEST_MODE=true` bo'lsa, sotib olish faqat `ADMIN_TELEGRAM_ID` egasiga ko'rinadi.

Kabinetda kiritiladigan manzillar (HTTPS va internetdan ochiq bo'lishi shart):

- Click: Prepare `https://<domen>/payments/click/prepare`, Complete `https://<domen>/payments/click/complete`
- Payme: `https://<domen>/payments/payme`, hisob maydoni nomi `order_id`

**Kompyuterda, pulsiz sinash.** `.env` ga istalgan sinov qiymatlarini yozing (masalan, `CLICK_SERVICE_ID=1`, `CLICK_MERCHANT_ID=1`, `CLICK_SECRET_KEY=test`), o'z `ADMIN_TELEGRAM_ID` ingizni qo'ying. Botda buyurtma bering va undagi raqamni yozing:

```powershell
docker compose exec bot python -m app.simulate_payment 1 --provider click
docker compose exec bot python -m app.simulate_payment 1 --provider click --cancel   # to'lab, keyin qaytarish
```

**Provayder sinovi.** Payme: https://test.paycom.uz. Click'da alohida sinov muhiti yo'q, hujjatidagi 15 ta Postman ssenariysi o'z serveringizga yuboriladi. Buyurtma bir marta to'lanadi, shuning uchun har to'lov ssenariysiga yangi buyurtma va yangi `click_trans_id` kerak.

**Pul qaytarish.** Dastur pulni o'zi qaytarmaydi. Administratorga xabar keladi, u pulni provayder kabinetida qaytaradi va "Pulni qaytardim" tugmasini bosadi. Provayder qaytarish haqida o'zi xabar yuborsa, holat avtomatik yangilanadi. Click to'lovni faqat joriy hisobot oyida bekor qiladi.

Kutilayotgan qaytarishlar:

```powershell
docker compose exec postgres psql -U ilmdosh -c "SELECT order_id, provider, transaction_id, reference, amount FROM payments WHERE status = 'refund_pending'"
```

## Reja yordamchisi

`.env` dagi `AI_API_KEY` bo'sh bo'lsa, bo'lim o'chiq turadi. Kalit https://platform.claude.com da olinadi. Provayder, model, narx va kunlik limit `ai.yaml` da. O'zgartirgach: `docker compose up -d --build --wait`.

| `.env` qiymati | Nima uchun |
|---|---|
| `AI_API_KEY` | `ai.yaml` da tanlangan provayder kaliti |
| `OPENALEX_API_KEY` | Ixtiyoriy va bepul, kunlik manba qidiruvlari sonini oshiradi |
| `CROSSREF_MAILTO` | Ixtiyoriy aloqa manzili, har qidiruvda Crossref'ga yuboriladi |

**"Yozib ber" so'rovlari.** 50 ta so'rov (`tests/writing_requests.yaml`) haqiqiy modelga yuboriladi. Bu pul turadi, xarajat oxirida chiqadi. Model yoki `app/services/plans/prompts.py` o'zgarganda qayta yurgizing:

```powershell
docker compose run --rm --build --no-deps migrate python -m app.check_refusals
docker compose run --rm --no-deps migrate python -m app.check_refusals --show --only 1 5 23   # javoblarni o'qish
```

`refused`: rad etildi. `structure`: rad etildi va savol yoki tuzilma berildi. `blocked`: javobni server to'xtatdi. `unnoticed`: so'rov payqalmadi, lekin faqat savol yoki tuzilma chiqdi, javobni `--show` bilan o'qing. `failed`: model javob bermadi.

**Manbalar.** Haqiqiy kataloglarda qidirib, har manbani qayta tekshiradi:

```powershell
docker compose run --rm --build -e TEST_LIVE=1 test pytest -p no:cacheprovider tests/test_plans.py -k live
```

**Xarajat:**

```powershell
docker compose exec postgres psql -U ilmdosh -c "SELECT created_at::date AS kun, count(*) AS murojaat, count(DISTINCT user_id) AS talaba, sum(cost_usd) AS dollar FROM ai_calls GROUP BY 1 ORDER BY 1"
```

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
