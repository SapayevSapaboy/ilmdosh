# Ilmdosh

Magistrantlar uchun Telegram bot: dissertatsiya rasmiylashtirishini tekshirish va ish rejasini tuzishga yordam.
Qoidalar: [.cursor/rules/ilmdosh.mdc](.cursor/rules/ilmdosh.mdc). Tuzilma: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Ishga tushirish (PowerShell)

Docker Desktop ishlab turgan bo'lishi kerak.

```powershell
Copy-Item .env.example .env
notepad .env                        # bo'sh qiymatlarni to'ldiring (DOMAIN va WEBHOOK_SECRET faqat serverda)
docker compose up -d --build --wait
Invoke-RestMethod http://localhost:8000/health
```

Majburiy qiymat bo'sh qolsa, xatoda uning nomi ko'rsatiladi. `BOT_TOKEN` ni @BotFather beradi.

`ENCRYPTION_KEY` ni kompyuterdan tashqarida ham saqlang va almashtirmang: usiz fayllar, zaxira nusxalar va panel kodlari ochilmaydi.

Serverga qo'yish, yangilash, zaxira va tiklash: [docs/RUNBOOK.md](docs/RUNBOOK.md).

## Kundalik buyruqlar

| Vazifa | Buyruq |
|---|---|
| Holat | `docker compose ps` |
| Loglar | `docker compose logs -f api bot worker engine backup` |
| Testlar | `docker compose run --rm --build test` |
| Kod uslubi | `docker compose run --rm --build test ruff check --no-cache .` |
| Migratsiyani qo'llash | `docker compose run --rm --build migrate` |
| Shablon yuklash | `docker compose run --rm --build migrate python -m app.load_template templates/<fayl>.yaml` |
| To'xtatish | `docker compose down` |

Shablon qoralama bo'lib saqlanadi. Qiymatlarni rasmiy hujjat bilan solishtirib, `source_date` ni to'ldirgach, buyruq oxiriga `--approve` qo'shing.
Fayl nomi: `<otm>.<til>.yaml`, til: `uz-latn`, `uz-cyrl`, `ru`, `kaa` yoki `en`.

`USE_DRAFT_TEMPLATES=true` bo'lsa, OTM shabloni tasdiqlanmaguncha qoralamasi ishlatiladi va talabaga natija dastlabki ekani aytiladi.
`templates/umumiy.*.yaml` barcha OTMlar uchun umumiy talab. OTMning o'z shabloni bo'lmasa, shu ishlatiladi. Bo'lsa, undagi bo'sh maydonlar umumiy talabdan olinadi. Hech bir OTMning talabi umumiysidan farq qilmasa, bot OTM nomini so'ramaydi.

`ADMIN_TELEGRAM_ID` ga o'z raqamli ID'ingizni yozsangiz, yangi OTM so'rovlari, natijadan shikoyatlar va tizimdagi nosozlik xabarlari botdan sizga keladi. `.env` o'zgargach: `docker compose up -d --wait`.

## Boshqaruv paneli

Manzil: http://localhost:8000/admin. Hisob faqat server buyrug'i bilan ochiladi. Buyruq parol so'raydi va QR kod chiqaradi, uni telefondagi Google Authenticator yoki shunga o'xshash ilovada skanerlang:

```powershell
docker compose exec api python -m app.create_admin ali --role admin
docker compose exec api python -m app.create_admin ali --reset      # parol yoki telefon almashsa
docker compose exec api python -m app.create_admin ali --disable    # hisobni yopish
```

| Ish | operator | admin |
|---|---|---|
| OTM qo'shish, shablon qoralamasi, sinov fayli | ha | ha |
| So'rovlar, ishlar, buyurtma va xatolarni ko'rish, tekshiruvni qayta boshlash | ha | ha |
| Talabadan faylni ochishga ruxsat so'rash | ha | ha |
| Shablonni tasdiqlash, OTM ma'lumotini o'zgartirish | yo'q | ha |
| Pul qaytarilganini belgilash, to'langan ishni qayta boshlash, fayl bo'yicha qaror | yo'q | ha |
| Foydalanuvchilar, statistika va amallar jurnali | yo'q | ha |

**Yangi OTM qo'shish.** "Shablonlar" > "Yangi OTM qo'shish", talab hujjatidagi qiymatlarni kiriting, hujjatda yo'qlarini bo'sh qoldiring. Keyin namuna faylda tekshirib ko'ring va tasdiqlang. OTM so'rovdan kelgan bo'lsa, so'rov sahifasida "Bajarildi" ni bossangiz, bot talabaga aytadi.

**Umumiy talabni tasdiqlash.** "Shablonlar" > "Umumiy talab" > kerakli til. Tahrirlash sahifasida talab hujjatining nomi va sanasini kiriting, qiymatlarni hujjat bilan solishtiring va "Tasdiqlash" ni bosing. Har til alohida tasdiqlanadi. Shundan keyin hisobotlarda "talab hali tasdiqlanmagan" degan ogohlantirish chiqmaydi.

**Talaba fayli** faqat u botda ruxsat bergach ochiladi. Ruxsat 3 kun amal qiladi, talaba uni bekor qila oladi, har ochish jurnalga yoziladi.

Kompyuterdagi panelni internetga ochmang. Serverda u HTTPS orqali ochiladi: [docs/RUNBOOK.md](docs/RUNBOOK.md).

## Bepul tuzatish

Har talaba bitta ishini bir marta bepul tuzattira oladi: hisobot ostidagi yoki "Ishlarim" dagi tugma orqali. To'lov ulanishi shart emas. Faylni tuzatib bo'lmasa, imkoniyat talabada qoladi. O'chirish uchun `tariffs.yaml` da `free_fix` ning `enabled` qiymatini `false` qiling va `docker compose up -d --build --wait` ni ishga tushiring.

Panelda bunday buyurtma narxi "bepul" deb ko'rinadi. U sotuv statistikasiga kirmaydi.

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

Kutilayotgan qaytarishlar panelda: "Buyurtmalar", holat "qaytarish kutayotgan to'lovi bor".

## Reja yordamchisi

`.env` dagi `AI_API_KEY` bo'sh bo'lsa, bo'lim o'chiq turadi. Kalit `ai.yaml` da tanlangan provayderdan olinadi: Gemini uchun https://aistudio.google.com, Claude uchun https://platform.claude.com. Provayder, model, narx va kunlik limit `ai.yaml` da. O'zgartirgach: `docker compose up -d --build --wait`.

| `.env` qiymati | Nima uchun |
|---|---|
| `AI_API_KEY` | `ai.yaml` da tanlangan provayder kaliti |
| `OPENALEX_API_KEY` | Ixtiyoriy va bepul, kunlik manba qidiruvlari sonini oshiradi |
| `CROSSREF_MAILTO` | Ixtiyoriy aloqa manzili, har qidiruvda Crossref'ga yuboriladi |

**"Yozib ber" so'rovlari.** 50 ta so'rov (`tests/writing_requests.yaml`) haqiqiy modelga yuboriladi. Bu pul turadi, xarajat oxirida chiqadi. Model yoki `app/services/plans/prompts.py` o'zgarganda qayta yurgizing:

```powershell
docker compose run --rm --build --no-deps bot python -m app.check_refusals
docker compose run --rm --no-deps bot python -m app.check_refusals --show --only 1 5 23   # javoblarni o'qish
```

`refused`: rad etildi. `structure`: rad etildi va savol yoki tuzilma berildi. `blocked`: javobni server to'xtatdi. `unnoticed`: so'rov payqalmadi, lekin faqat savol yoki tuzilma chiqdi, javobni `--show` bilan o'qing. `failed`: model javob bermadi.

**Manbalar.** Haqiqiy kataloglarda qidirib, har manbani qayta tekshiradi:

```powershell
docker compose run --rm --build -e TEST_LIVE=1 test pytest -p no:cacheprovider tests/test_plans.py -k live
```

**Xarajat** panelda, "Statistika" bo'limida.

## Javoblar statistikasi

Hisobot ostidagi ikki savolga javoblar, har bir talaba bir marta sanaladi:

```powershell
docker compose exec postgres psql -U ilmdosh -c "SELECT count(DISTINCT user_id) AS javob_bergan, count(DISTINCT user_id) FILTER (WHERE useful) AS foydali, count(DISTINCT user_id) FILTER (WHERE would_buy) AS olardi FROM feedback"
```

## Namunalarni tekshirish

DOCX fayllarni `tests/samples/` ga soling (git'ga tushmaydi) va PowerShell'da yurgizing:

```powershell
docker compose run --rm --build --no-deps -v "${PWD}/tests/samples:/srv/tests/samples" engine python -m app.check_samples tests/samples --template templates/umumiy.uz-latn.yaml
```

PDF hisobotlar `tests/samples/reports/` da paydo bo'ladi. Buyruq oxiriga `--fix` qo'shilsa, tuzatilgan nusxa va o'zgarishlar hisoboti `tests/samples/fixed/` ga yoziladi, asl fayl o'zgarmaydi. Fayllar kompyuterdan chiqmaydi, ekranga ularning matni chiqmaydi.

`docker compose down -v` baza, fayllar va zaxira nusxalarni ham o'chiradi.
