-- Finance plugin category catalogue mirrors the shared data-validation list:
-- '1. Операции'!B2:B1285 -> '3. Аналитика'!A2:A20.
-- The same 19 category names are available for both income and expense operations.
-- Legacy names remain linked to old operations but are archived, not deleted.
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_pitanie','Питание','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Питание' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_pitanie','Питание','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Питание' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_deti','Дети','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Дети' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_deti','Дети','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Дети' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_roditeli','Родители','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Родители' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_roditeli','Родители','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Родители' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_benzin','Бензин','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Бензин' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_benzin','Бензин','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Бензин' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_bytovye','Бытовые расходы','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Бытовые расходы' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_bytovye','Бытовые расходы','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Бытовые расходы' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_stroitelstvo','Строительство','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Строительство' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_stroitelstvo','Строительство','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Строительство' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_kommunalnye','Коммунальные расходы','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Коммунальные расходы' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_kommunalnye','Коммунальные расходы','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Коммунальные расходы' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_odezhda','Одежда','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Одежда' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_odezhda','Одежда','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Одежда' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_krasota_zdorovie','Красота и Здоровье','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Красота и Здоровье' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_krasota_zdorovie','Красота и Здоровье','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Красота и Здоровье' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_dom_zhivotnye','Дом. Животные','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Дом. Животные' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_dom_zhivotnye','Дом. Животные','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Дом. Животные' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_remont_mashin','Ремонт и обслуживание машин','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Ремонт и обслуживание машин' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_remont_mashin','Ремонт и обслуживание машин','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Ремонт и обслуживание машин' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_ozon','OZON','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='OZON' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_ozon','OZON','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='OZON' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_razvlecheniya','Развлечения и праздники, подарки','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Развлечения и праздники, подарки' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_razvlecheniya','Развлечения и праздники, подарки','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Развлечения и праздники, подарки' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_samoobrazovanie','Самообразование','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Самообразование' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_samoobrazovanie','Самообразование','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Самообразование' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_svyaz_internet','Связь и интернет','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Связь и интернет' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_svyaz_internet','Связь и интернет','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Связь и интернет' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_uslugi','Услуги','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Услуги' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_uslugi','Услуги','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Услуги' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_vyvod_nalichnyh','Вывод в наличные','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Вывод в наличные' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_vyvod_nalichnyh','Вывод в наличные','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Вывод в наличные' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_nalichnye','Наличные','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Наличные' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_nalichnye','Наличные','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Наличные' AND kind='income');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_exp_korrektirovka','Корректировка','expense',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Корректировка' AND kind='expense');
INSERT INTO finance_categories(id,name,kind,archived,revision)
SELECT 'rule_inc_korrektirovka','Корректировка','income',0,'rules_014'
WHERE NOT EXISTS (SELECT 1 FROM finance_categories WHERE name='Корректировка' AND kind='income');
UPDATE finance_categories SET archived=0 WHERE name IN ('Питание','Дети','Родители','Бензин','Бытовые расходы','Строительство','Коммунальные расходы','Одежда','Красота и Здоровье','Дом. Животные','Ремонт и обслуживание машин','OZON','Развлечения и праздники, подарки','Самообразование','Связь и интернет','Услуги','Вывод в наличные','Наличные','Корректировка');
UPDATE finance_categories SET archived=1 WHERE name NOT IN ('Питание','Дети','Родители','Бензин','Бытовые расходы','Строительство','Коммунальные расходы','Одежда','Красота и Здоровье','Дом. Животные','Ремонт и обслуживание машин','OZON','Развлечения и праздники, подарки','Самообразование','Связь и интернет','Услуги','Вывод в наличные','Наличные','Корректировка');
