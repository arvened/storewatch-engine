# ШАБЛОН еженедельного письма бренду (EU Price Index / Precivista)
Черновик 26.12.2026. Не отправлено. Отправляет только Эдвард.
Основа: образец COSRX (sample-weekly-cosrx.md) + схема «три цифры недели сверху, строка о данных внизу».
Правила: решение о цене принимает бренд — советов «что делать» в письме нет, только «что заметно».
Названия магазинов — только в закрытом письме бренду. Перед отправкой: живая проверка 2–3 карточек «нет в наличии», пересчёт на день отправки.
Для США/Канады/Латинской Америки письмо идёт от Precivista (свой сайт и почта), для Европы — от EU Price Index. Сравнение «ЕС против США» — позже, когда наберётся история по США.

## Поля, которые подставляет сборщик
- {BRAND}, {INDEX_NAME} (EU Price Index | Precivista), {SITE}, {WEEK} (даты), {CURRENCY}
- {N_SHOPS}, {N_LISTINGS} — магазины/группы и карточки бренда (копии одного прайса считаются один раз)
- Цифра 1 {AVG_PRICE_CHANGE}: изменение средней цены карточек бренда к прошлой неделе, %
- Цифра 2 {PROMO_SHARE} / {PROMO_DEPTH}: доля карточек со скидкой (есть «старая цена») и средняя глубина скидки
- Цифра 3 {OOS_NOW} / {OOS_7PLUS}: карточек «нет в наличии» 2+ ночи подряд сейчас / из них 7+ дней
- Исключать из «пустых полок»: futterhaus.de, happyzoo.fr; tiierisch.de помечать отдельно; магазины с флагом «всегда в наличии» (например, k-beauty.at)

---
Subject: {BRAND} in online shops, week of {WEEK}: {OOS_NOW} empty shelves
(Когда сборщик начнёт считать цифру 1, можно добавить в тему: ", average price {AVG_PRICE_CHANGE}". До этого пустых полей в теме нет.)

Hello {BRAND} team,

Every night {INDEX_NAME} reads public prices and stock status in online shops. This week for {BRAND}: {N_SHOPS} shops and shop groups, {N_LISTINGS} listings.

**This week in three numbers**
- Average price: {AVG_PRICE_CHANGE} vs last week
- On promotion: {PROMO_SHARE} of listings, average discount {PROMO_DEPTH}
- Empty shelves: {OOS_NOW} listings out of stock 2+ nights, {OOS_7PLUS} of them for 7+ days
(Пока цифры 1 и 2 не считаются, эти две строки не выводятся.)

**1. Empty shelves** (up to 5 lines: product — shop (country) — since)
**2. Range changes** (removed / added)
**3. Same product, different price by country** (same barcode, in stock, 3+ shops; shelf prices incl. local VAT) (правило 26.12.2026: цены с НДС, как на полке, разрыв без НДС не показываем; один штрихкод, в наличии, 2+ страны и 3+ магазина; цены в {CURRENCY}; медиана разрыва + 2 самых больших примера. Для Precivista сравнение внутри одной валюты, иначе с пересчётом по курсу на день и пометкой)
**4. Worth noticing this week** (1–2 facts, no advice: what changed most, not what to do)

**What makes us different**
- Nothing to set up. Just send your brand name. We match your products by barcode, including in shops you may not know about.
- A ready picture, not a tool. Every week you get a report on where and at what price your brand is sold in our EU countries.
- Open terms. The price is on our website, billing is monthly, and the first report is free.
(Решение 28.12.2026, «Да, передай». Проверено по eupriceindex.com/brands/: «Within 2 working days you get a free report», планы «€… per month». Только для EU Price Index; у Precivista сайта пока нет.)

Первая строка для первого, холодного письма (не для еженедельного, где бренд уже назван): «Send us your brand name, and in 2 working days you will see where and at what price it is sold across our EU countries. The first report is free.»
Не писать: «ежедневно», «сравниваем страны» как главное отличие, «контроль цен магазинов»/давление на РРЦ, «только мы сопоставляем автоматически», имена конкурентов.

Your assistant can quickly put together a general overview. We bring a weekly snapshot you can check, from online shops in {COUNTRIES}: each product listed names its shop, prices are as read on {READ_DATES}, [the empty shelves were opened once more before this letter,] and zero prices and incomplete shop readings are kept out of the numbers. With this list you can go to your distributor.
(Решение 26.12.2026, «Да, добавить». {COUNTRIES} — страны из карточек бренда за неделю; часть про пустые полки — только если робот их перепроверил; про карантин скачков не пишем: скачки ±40% только помечаются, а не откладываются.)

The index takes this routine off your hands: you get a ready picture of the market and decide what to do with price and stock. If this weekly view is useful, just reply and I will send the next one.

If this is not relevant for you, reply "no" and I will not write again.

Best regards,
Eduard
{INDEX_NAME} · {SITE}

Data: public shelf data only (prices, stock status, listings as shown to any visitor). We do not use your sales, costs or any internal data. How we collect: {SITE}/bot/

---
## Пример, заполненный по COSRX (неделя 17–23.12.2026)
Цифры 1 и 2 сборщик пока не считает, поэтому в примере их нет. Цифра 3 и разделы 1–3 — из готовых данных 23.12.

Subject: COSRX in EU online shops, week of 17–23 Dec: 25 empty shelves

This week in numbers
- Empty shelves: 25 listings out of stock 2+ nights, 11 of them for 7+ days

1. Empty shelves
- Ultra-Light Invisible Sunscreen: out at holyskin.fr (FR) since 21 Dec, at dermaspace.dk (DK) since 12 Dec. [ПРОВЕРИТЬ перед отправкой: у группы koreanbeauty.* пусто с 23.12 — это может быть 1 ночь, тогда не включать]
- Full Fit Propolis Lip Sleeping Mask 20 g: out at purida.de (DE) since 8 Dec.
- Salicylic Acid Daily Gentle Cleanser: out at lovemycosmetic.de (DE) since 10 Dec.
- Back in stock: Advanced Snail 96 Mucin Power Essence 100 ml at purida.de after 3 days. Typical restock time: 3 days.

2. Range changes
- Removed: Master Patch Basic 90 pcs at dermaspace.dk (22 Dec); Advanced Snail 96 Essence 100 ml at skinshop.ie (21 Dec).
- Added: 3 new COSRX products at feelmyskin.fr (FR) on 20 Dec.

3. Same product, different price by country
52 products in 2+ euro countries and 3+ shops, median gap 62%. [пересчитать по правилу 2+ страны / 3+ магазина]
- Rice Overnight Spa Mask 60 ml: 9.99 € (DE) vs 25.95 € (FI), +160%.
- Advanced Snail 92 Cream Tube 50 g: 6.99 € (DE) vs 18.50 € (FI), +165%.

4. Worth noticing this week
- The sunscreen is out of stock in several places at once (FR, DK; the 8-country shop group to be checked).
