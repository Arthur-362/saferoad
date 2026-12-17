-- Топ-10 «ячейка × день недели × часть суток» по числу тяжёлых ДТП
SELECT ci, cj, region, weekday, part_of_day, n AS accidents, severe
FROM agg_cell_slot WHERE dataset_id = {ds}
ORDER BY severe DESC LIMIT 10
