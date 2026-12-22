# Ilmdosh arxitekturasi

## Papkalar

```text
app/
  bot/           Telegram kirish qatlami (aiogram): xabar, tugma, FSM
  api/           HTTP kirish qatlami (FastAPI): /health, to'lov xabarlari, admin panel
  services/      biznes mantiq: tekshiruv, shablon, buyurtma, reja
  repositories/  baza so'rovlari
  models/        SQLAlchemy modellari
  worker/        arq vazifalari, services ni chaqiradi
  engine/        talaba faylini ochadigan alohida konteyner
docengine/       Word tahlili, tekshiruvi va tuzatishi
migrations/      Alembic migratsiyalari
locales/         foydalanuvchi matnlari: uz, ru
tests/           testlar
docs/            hujjatlar, server uchun RUNBOOK.md
```

## Bog'liqlik yo'nalishi

```text
bot, api, worker -> services -> repositories -> models -> PostgreSQL
                       |
                       +-> docengine (bayt va shablon kiradi, natija chiqadi)
```

- Bot, api va worker bazaga to'g'ridan-to'g'ri murojaat qilmaydi.
- `docengine` `app` dan hech narsa import qilmaydi. Baza, Telegram, S3 va AI haqida bilmaydi.
- `docengine` matn emas, `message_key` va `params` qaytaradi. Tarjima `locales` dan olinadi.

## Tekshiruv oqimi

1. Bot faylni qabul qiladi, hajmi va turini tekshiradi. "Qabul qilindi" deb faqat fayl saqlangandan keyin yozadi: orada bot o'chsa, talaba faylni qayta yuborishini biladi.
2. Service faylni S3 ga saqlaydi, `documents` va `checks` yozuvini yaratadi, navbatga faqat `check_id` ni qo'yadi.
3. Worker faylni S3 dan, shablonni bazadan oladi va `engine` ga yuboradi. DOC bo'lsa, u LibreOffice orqali DOCX qiladi.
4. Shablonlar birlashtiriladi: fakultet > OTM > umumiy. Hech bir OTM ning talabi umumiysidan farq qilmasa, bot OTMni so'ramaydi (`university_matters`).
   Faylda boblar ham, mundarija ham topilmasa (`looks_like_thesis`), hisobot tuzilmaydi: bot "to'g'ri faylmi?" deb so'raydi. Talaba "Baribir tekshirish" ni bossa, `checks.confirmed` bilan qayta tekshiriladi.
5. `docengine` xatolar ro'yxatini qaytaradi, natija `issues` ga yoziladi, PDF hisobot S3 ga tushadi.
6. Bot bazadagi holatni kuzatib, bitta xabarni yangilab turadi va PDF'ni yuboradi (`app/bot/progress.py`). Worker Telegram'ga murojaat qilmaydi.
7. Worker har yarim soatda muddati o'tgan fayllarni va ularning yozuvlarini o'chiradi. `feedback` javoblari ishga bog'lanmagan holda qoladi.

Faylni worker emas, `engine` konteyneri ochadi, har birini alohida jarayonda (`app/engine/check_file.py`). Jarayon 5 daqiqada LibreOffice bilan birga to'xtatiladi. Navbatdan tushib qolgan yoki worker o'chib qolgani uchun tugamagan tekshiruvni `recover` har daqiqada topadi.

Kunlik limit Redis'da fayl kaliti bo'yicha sanaladi, kun Toshkent vaqti bilan almashadi. Natija bermagan tekshiruv limitga qaytariladi.

Bazada dissertatsiya so'zlari turmaydi: `issues` da faqat bet, bo'lim va sarlavha raqami bor. Matn parchalari faqat PDF hisobotda.

Talaba natijani xato deb bilsa, hisobot ostidagi tugma orqali yozadi (`complaints`). Administratorga Telegram'da faqat ish raqami boradi, izoh panelda ko'rinadi va ish bilan birga o'chadi.

## Tuzatish oqimi

Asl fayl o'zgarmaydi. Tuzatuvchi yangi DOCX yaratadi, keyin matn, formula, rasm va izohlar oldingisi bilan solishtiriladi. Ruxsat etilmagan farq topilsa, `IntegrityError` qaytadi va fayl berilmaydi. Ruxsat etilgan farq faqat jurnalga yozilgan raqamlar, mundarija va bet raqamlari. Format `Ilmdosh ...` nomli yangi Word uslublariga yoziladi, muallif uslublari o'zgarmaydi. Keyin yangi fayl tekshiruvchidan qayta o'tadi.

## Buyurtma va to'lov oqimi

1. Bot tekshirilgan ish uchun buyurtma ochadi (`created`, 24 soat) va Click yoki Payme sahifasiga havola beradi.
2. Provayder `app/api/payments.py` manziliga murojaat qiladi. `ClickProvider` va `PaymeProvider` imzo yoki parolni, summa va maydonlarni tekshiradi, umumiy mantiq `app/services/payments/core.py` da.
3. Pul o'tgach, bitta tranzaksiyada to'lov `paid`, buyurtma `paid` bo'ladi va tuzatish ishi (`fixes`) yaratiladi. Keyin navbatga qo'yiladi; navbat ishlamasa, `recover` topadi.
4. Worker faylni alohida jarayonda tuzatadi. Bot natijani yuborgach, buyurtma `delivered` bo'ladi.
5. Muddat ichida yangi versiyalar qabul qilinadi. Muddat tugagach, buyurtma `expired`.

**Bepul tuzatish.** `free` tarifli, narxi 0 bo'lgan buyurtma darhol `paid` holatida ochiladi, `paid_at` esa bo'sh qoladi, shuning uchun u sotuv hisoblanmaydi. Tuzatib bo'lmasa, `cancelled` bo'ladi va talaba boshqa fayl bilan yana urinadi. Bir talabaga bitta ekanini `uq_orders_free` indeksi kafolatlaydi.

```text
created -> paid -> delivered -> expired
paid -> cancelled (faqat bepul)
created -> cancelled | expired          expired -> paid (kechikkan to'lov)
paid, delivered, expired -> refund_pending -> refunded
```

To'liq jadval: `app/services/order_status.py`. Undan tashqari o'tish `TransitionError` beradi.

- **Summa.** Baza va Click so'mda, Payme tiyinda. Aylantirish faqat `payme.py` da.
- **Bir marta ochilish.** Har amal avval buyurtma qatorini qulflaydi. Bazada ham cheklov bor: `(provider, transaction_id)` yagona, bir buyurtmada bitta `paid` to'lov, bitta faol tuzatish.
- **Ikkinchi to'lov.** Click pulni olib bo'lgan bo'lsa, javob muvaffaqiyatli bo'ladi va to'lov `refund_pending` ga o'tadi. Payme'ga rad javobi beriladi, pulni u o'zi qaytaradi.
- **O'sha ishmi.** Birinchi fayldan so'z uchliklarining 400 ta hash'i saqlanadi, matnning o'zi emas. O'xshashlik 50% dan past bo'lsa, natija administrator ruxsatini kutadi. Buyurtma yopilgach, hash'lar o'chiriladi.
- **Xabarlar.** Pul va ko'rik xabarlari `notices` ga o'sha tranzaksiyada yoziladi, bot ularni yuboradi. Administratorga xabar yuborib bo'lmasa, yo'qolmaydi, keyin qayta uriniladi.
- **O'chirish.** Ish o'chirilsa yoki 14 kun o'tsa, tuzatilgan fayl ham o'chadi. Buyurtma va to'lov yozuvi hisob uchun qoladi.

Serverda `/payments/payme` ga Caddy faqat Payme manzillarini (185.234.113.1-15) kiritadi.

## Boshqaruv paneli

`app/api/admin` (FastAPI, Jinja2, HTMX) -> `app/services/admin` -> `app/repositories/panel.py`. Alohida frontend yo'q, HTMX fayli `static/` ichida, tashqi manzildan hech narsa yuklanmaydi. Panel Telegram'ga murojaat qilmaydi: talabaga xabarlar `notices` orqali botdan ketadi. Panel fayllarni ochib tahlil qilmaydi, sinov fayllarini ham worker tekshiradi.

- **Kirish.** Parol (scrypt) va TOTP, har kod bir marta ishlaydi. Login, manzil va ikkalasi bo'yicha urinishlar Redis'da cheklanadi. Seans Redis'da, tokenning o'zi emas, hash'i turadi; parol almashsa yoki hisob yopilsa, seans tugaydi. Har formada CSRF belgisi bor, boshqa saytdan kelgan so'rov tanasi o'qilmasdan rad etiladi.
- **Forma.** `template_form.py` formani `TemplateConfig` dan tuzadi. Yangi talab maydoni qo'shilsa, faqat `locales/admin.json` ga nomi yoziladi.
- **Versiyalar.** Tasdiqlangan versiya tahrirlansa, yangi qoralama ochiladi. Saqlash va tasdiqlash odam ko'rgan holatga bog'langan: shablon orada o'zgargan bo'lsa, amal rad etiladi.
- **Sinov.** `template_trials` talabalar ishidan alohida. Namuna tekshiruvdan keyin, hisobot bir kundan keyin o'chiriladi.
- **Qayta boshlash.** To'langan ish qayta boshlansa, buyurtma `refund_pending` dan `paid` ga qaytadi (`order_status.reopen`) va qaytarish xabari bekor bo'ladi. Pul qaytarilgan bo'lsa, buning iloji yo'q.
- **Talaba fayli.** `file_access` ga talaba botda ruxsat beradi. `AccessService.open` faylni berishdan oldin `audit_log` ga yozadi. Rad etilgan ish uchun qayta so'ralmaydi.
- **Statistika.** Ishlar 14 kunda o'chgani uchun tekshiruvlar soni `daily_checks` da kun va shablon bo'yicha yuritiladi, unda shaxsiy ma'lumot yo'q.

TOTP kalitlari bazada shifrlangan. Serverda api haqiqiy manzilni Caddy'dan oladi (`FORWARDED_ALLOW_IPS`), shuning uchun urinishlar cheklovi hammaga umumiy bo'lib qolmaydi.

## Reja oqimi

Bot -> `app/services/plans` -> AI provayderi. Worker qatnashmaydi. Bu oqim `documents` va S3 ga murojaat qilmaydi, shuning uchun dissertatsiya fayli AI ga tusha olmaydi.

```text
answers -> variants -> outline -> goal -> review -> ready
```

Har qadam `plans` jadvalida saqlanadi, talaba istalgan joyidan davom ettiradi. Reja o'zgarsa, undan keyingi qadamlar va manbalar o'chiriladi. Variant tanlanguncha javoblarni tuzatish mumkin, shunda variantlar qayta tuziladi. `version` eski tugmalar yangi rejaga ta'sir qilishining oldini oladi.

- **Provayder.** `AIProvider` interfeysi (`app/services/ai`), tanlov `ai.yaml` da. AI ga faqat mavzu, yo'nalish, javoblar, reja, maqsad va vazifalar ketadi. Matndan telefon, pochta va Telegram manzillari olib tashlanadi. Claude rad etsa, API tavsiya qilgan boshqa modelga o'tadi (`fallbacks`).
- **Chegara, 1-qatlam.** `prompts.py`: matn yozmaslik, talaba yozganini buyruq emas, ma'lumot deb qarash. Talaba matni ko'rsatmaga qo'shilmaydi, alohida JSON bo'lib boradi.
- **Chegara, 2-qatlam.** Javob sxemasida matn uchun maydon yo'q (`answers.py`). `guard.py` har maydonni tekshiradi: savol savolmi, sarlavha va dalil gap emasmi, uzunligi va soni. Mos kelmasa bir marta qayta so'raladi, keyin bloklanadi.
- **Limit va xarajat.** `ai_calls`: har so'rov, holati, tokenlar, narxi, matnsiz. Javobsiz qolgan so'rov limitga kirmaydi. Xizmat band bo'lsa (429, 5xx, aloqa uzilishi), so'rov 5, 20 va 40 soniyadan keyin o'zi takrorlanadi (`BUSY_PAUSES`), hammasi 220 soniya ichida.
- **Manbalar.** AI faqat kalit so'z beradi. Har paragrafga 4 ta so'rov: ikkitasi inglizcha, bittasi ruscha, bittasi o'zbekcha. `sources.py` ruscha va o'zbekchasini OpenAlex dan (har biridan bittadan manba), inglizchasini avval OpenAlex, keyin Crossref dan qidiradi, jami 4 tagacha. DOI doi.org reyestrida tasdiqlanmasa, manba ko'rsatilmaydi. Katalog javob bermasa, bu "topilmadi" emas, "qidirib bo'lmadi" deb aytiladi.
- **Fayl.** `docengine/plan_document.py` DOCX ni talabaning OTM shabloni bo'yicha tuzadi. OTM tanlanmagan bo'lsa, umumiy ko'rinishda.

Bot javobni kutib turadi: AI ga 220, manbalarga 50 soniyagacha. Shuning uchun bir vaqtda 100 tagacha xabar ishlanadi (`MAX_UPDATES_AT_ONCE`), fayl yuklab olish esa 10 ta bilan cheklangan. Bitta talabaning navbatda 5 tadan ortiq xabari turmaydi, ortig'i tashlab yuboriladi (`app/bot/flood.py`).

## Ishonch chegaralari

- Yuklangan fayl ishonchsiz. U faqat `engine` ichida ochiladi. Bu konteynerda kalit, baza va internet yo'q, u faqat worker bilan gaplashadi (`app/engine/wire.py`). Worker uning javobiga ham ishonmaydi: fayl nomlari va hajmini tekshiradi.
- Worker, baza, Redis, MinIO va zaxira internetga chiqmaydi (`inner` tarmog'i). Telegram va AI bilan faqat bot gaplashadi.
- Konteynerlarda ortiqcha huquq yo'q, dastur root emas va o'z fayllarini o'zgartira olmaydi. Xotira va jarayonlar soni cheklangan.
- Har xizmat faqat o'ziga kerak kalitlarni oladi (`docker-compose.yml`). MinIO'ning bosh hisobi dasturga berilmaydi.
- **Shifrlash.** `app/crypto.py`, AES-256-GCM. Fayllar, zaxira va TOTP uchun `ENCRYPTION_KEY` dan alohida kalitlar chiqariladi. Shifr fayl nomiga bog'langan, shuning uchun fayllarni o'zaro almashtirib bo'lmaydi.
- **Saqlash muddati.** Ish 14 kun, sinov 1 kun, talab hujjati so'rov yopilgach 30 kun, ko'pi bilan 180 kun. Worker'ning `purge` vazifasi har yarim soatda o'chiradi. Bazada yozuvi yo'q faylni MinIO qoidasi biroz keyinroq o'chiradi.
- **Xatolar.** Har xizmat xato turi va kod qatorini Redis'ga qo'yadi, bot ularni Sentry'ga yuboradi (`app/errors.py`). Kutubxona xatolarining matni logga ham, Sentry'ga ham tushmaydi.
- **Holat.** `/health` butun tizimni, `/health/api` (Docker uchun) faqat api'ga keraklilarini tekshiradi. Worker o'zi va `engine` tirikligini Redis'ga yozib turadi. Ishlamay qolgan qismni bot administratorga aytadi (`app/bot/watch.py`).
- **Zaxira.** `app/backup.py` har kecha soat 3 da bazadan nusxa oladi, uni vaqtinchalik bazaga tiklab solishtiradi.
- PostgreSQL shablon, holat va natijani, S3 fayllarni, Redis navbat, FSM va kunlik limitni saqlaydi.
