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
docengine/       Word tahlili, tekshiruvi va tuzatishi
migrations/      Alembic migratsiyalari
locales/         foydalanuvchi matnlari: uz, ru
tests/           testlar
docs/            hujjatlar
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

1. Bot faylni qabul qiladi, hajmi va turini tekshiradi.
2. Service faylni S3 ga saqlaydi, `documents` va `checks` yozuvini yaratadi, navbatga faqat `check_id` ni qo'yadi.
3. Worker faylni S3 dan, shablonni bazadan oladi. DOC bo'lsa, LibreOffice orqali DOCX qiladi.
4. Shablonlar birlashtiriladi: fakultet > OTM > umumiy.
5. `docengine` xatolar ro'yxatini qaytaradi, natija `issues` ga yoziladi, PDF hisobot S3 ga tushadi.
6. Bot bazadagi holatni kuzatib, bitta xabarni yangilab turadi va PDF'ni yuboradi (`app/bot/progress.py`). Worker Telegram'ga murojaat qilmaydi.
7. Worker har yarim soatda muddati o'tgan fayllarni va ularning yozuvlarini o'chiradi. `feedback` javoblari ishga bog'lanmagan holda qoladi.

Har bir fayl worker ichida alohida jarayonda tekshiriladi (`app/worker/check_file.py`). U parollarni ko'rmaydi va 5 daqiqada LibreOffice bilan birga to'xtatiladi. Navbatdan tushib qolgan yoki worker o'chib qolgani uchun tugamagan tekshiruvni `recover` har daqiqada topadi.

Kunlik limit Redis'da fayl kaliti bo'yicha sanaladi, kun Toshkent vaqti bilan almashadi. Natija bermagan tekshiruv limitga qaytariladi.

Bazada dissertatsiya so'zlari turmaydi: `issues` da faqat bet, bo'lim va sarlavha raqami bor. Matn parchalari faqat PDF hisobotda.

## Tuzatish oqimi

Asl fayl o'zgarmaydi. Tuzatuvchi yangi DOCX yaratadi, keyin matn, formula, rasm va izohlar oldingisi bilan solishtiriladi. Ruxsat etilmagan farq topilsa, `IntegrityError` qaytadi va fayl berilmaydi. Ruxsat etilgan farq faqat jurnalga yozilgan raqamlar, mundarija va bet raqamlari. Format `Ilmdosh ...` nomli yangi Word uslublariga yoziladi, muallif uslublari o'zgarmaydi. Keyin yangi fayl tekshiruvchidan qayta o'tadi.

## Reja oqimi

Bot -> services -> AI provayderi. Manbalar faqat Crossref va OpenAlex dan. Bu oqim `documents` va S3 ga murojaat qilmaydi, shuning uchun dissertatsiya fayli AI ga tusha olmaydi.

## Ishonch chegaralari

- Yuklangan fayl ishonchsiz. U faqat worker ichida ochiladi.
- 9-bosqichda shu worker internetdan uziladi. Shuning uchun Telegram va AI ga chiqadigan vazifalar boshidan unga qo'shilmaydi, ular tarmoqqa chiqadigan alohida jarayonda bajariladi.
- PostgreSQL shablon, holat va natijani, S3 fayllarni, Redis navbat, FSM va kunlik limitni saqlaydi.
