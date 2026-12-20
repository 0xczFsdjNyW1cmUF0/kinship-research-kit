"""Fictional Russian notes only."""
from pathlib import Path
import runpy
import unittest

extract = runpy.run_path(str(Path(__file__).with_name("onboard_people.py")))["extract"]
NAME = "Листовой Иван Петрович"
FATHER = "Листовой Пётр Сергеевич"
MOTHER = "Листовая Анна Павловна"
WIFE = "Листовая Ольга Семёновна"


class People(unittest.TestCase):
    def test_text_cards(self):
        text = (f"# Семья\n\n## {NAME} (1891–1972)\n- **Отец:** {FATHER}\n"
                f"- мать — {MOTHER}\n- жена: {WIFE}\n\n**{FATHER}**\n"
                "Родился 15 марта 1862 г.\nУмер: 02.03.1930\n")
        rows = list(extract(text,".md"))
        self.assertEqual(rows[0],dict(line=3,end_line=6,name=NAME,birth="1891",death="1972",
                                     father=FATHER,mother=MOTHER,spouse=WIFE,review=False))
        self.assertEqual(rows[1]["name"],FATHER)
        self.assertEqual(rows[1]["birth"],"1862-03-15")
        self.assertEqual(rows[1]["death"],"1930-03-02")
        self.assertEqual((rows[1]["line"],rows[1]["end_line"]),(8,10))
        self.assertEqual(len(rows),2)

    def test_markers_and_overview(self):
        text = (f"- [P-0001] {NAME} (1891-1972)\r\n"
                f"2. ФИО [P2]: {FATHER}; родился: 1862; умер: 1930\r\n"
                f"**{MOTHER}**\r\n")
        rows = list(extract(text,"txt"))
        self.assertEqual([x["name"] for x in rows],[NAME,FATHER,MOTHER])
        self.assertTrue(rows[-1]["review"])
        self.assertEqual(rows[1]["birth"],"1862")
        self.assertEqual(rows[1]["death"],"1930")

    def test_uncertain_never_becomes_a_fact(self):
        text = (f"ФИО: {NAME}; отец: не {FATHER}; мать: {MOTHER}?; "
                f"жена: возможно {WIFE}; родился: 1891 или 1892\n"
                f"ФИО: {MOTHER}\nОтец: {NAME}\nОтец: {FATHER}\nУмерла: 31.02.1990\n")
        rows = list(extract(text,".txt"))
        self.assertEqual(len(rows),2)
        for row in rows:
            self.assertTrue(row["review"])
            for key in ("birth","death","father","mother","spouse"):
                self.assertEqual(row[key],"")

    def test_no_prose_templates_or_code(self):
        sample = (f"Заполните ФИО: {NAME}\nНе отец: {FATHER}\n"
                  f"Он упоминает {NAME} как соседа.\n"
                  f"```md\nФИО: {NAME}\n```\n# Инструкция\n## {FATHER} (1862–1930)\n"
                  f"# Реестр\nФИО: {MOTHER}\n\nОтец: {NAME}\n")
        rows = list(extract(sample,".md"))
        self.assertEqual([x["name"] for x in rows],[MOTHER])
        self.assertEqual(rows[0]["father"],"")
        self.assertFalse(list(extract(sample,".ged")))

    def test_tables(self):
        for sep,ext in ((",","csv"),(";","CSV"),("\t",".tsv")):
            text = "\ufeff"+sep.join(["ID","Фамилия","Имя","Отчество","Год рождения","Мать","Комментарий"])+"\r\n"
            text += sep.join(["P1",*NAME.split(),"1891",MOTHER,'"строка\nпродолжение"'])+"\r\n"
            text += sep.join(["P2",*FATHER.split(),"1862","",""])+"\r\n"
            first,second = extract(text,ext)
            self.assertEqual((first["name"],first["mother"],first["birth"]),(NAME,MOTHER,"1891"))
            self.assertEqual((first["line"],first["end_line"],second["line"],second["end_line"]),(2,3,4,4))
        table = f"| ФИО | Отец | Супруга |\n| --- | :--- | ---: |\n| {NAME} | {FATHER} | {WIFE} |"
        row, = extract(table,".md")
        self.assertEqual((row["line"],row["father"],row["spouse"]),(3,FATHER,WIFE))
        row, = extract(f"full_name,birth_date,mother_name\n{NAME},1891-04-03,{MOTHER}",".csv")
        self.assertEqual(row["birth"],"1891-04-03")

    def test_ambiguous_headers_and_dates(self):
        self.assertFalse(list(extract(f"ФИО,ФИО\n{NAME},{FATHER}",".csv")))
        self.assertFalse(list(extract(f"person_id,preferred_label\nP1,{NAME}",".csv")))
        row, = extract(f"{NAME} (1972–1891)",".txt")
        self.assertTrue(row["review"])
        self.assertFalse(row["birth"] or row["death"])

    def test_short_forms_and_corrections(self):
        row, = extract(f"P-001 | {NAME} (р. 1891)",".txt")
        self.assertEqual(row["birth"],"1891")
        row, = extract(f"ФИО: {NAME}\nОтец: {FATHER}\nНе подтверждено.",".md")
        self.assertEqual(row["father"],"")
        self.assertTrue(row["review"])
        row, = extract(f"ФИО,Год рождения,Дата смерти\n{NAME},1891-08-03,1891-05-01",".csv")
        self.assertTrue(row["review"])
        self.assertFalse(row["birth"] or row["death"])

    def test_explicit_couple(self):
        text = f"крестьянин {NAME} и законная жена его {WIFE}, оба православные."
        for ext in (".txt",".tsv",".md"):
            row, = extract(text,ext)
            self.assertEqual((row["name"],row["spouse"],row["review"]),(NAME,WIFE,False))
            for prefix in ("Не подтверждено: ","Пример: ","Возможно, "):
                self.assertFalse(any(not x["review"] for x in extract(prefix+text,ext)))

    def test_rejected_context_and_following_correction(self):
        text = f"## Отклонённые гипотезы\n### {NAME}\nОтец: {FATHER}\n## Документы\nФИО: {MOTHER}; рождение: 1892"
        first,second = extract(text,"md")
        self.assertTrue(first["review"])
        self.assertEqual((first["line"],first["end_line"],first["father"]),(2,3,""))
        self.assertFalse(second["review"])
        formula = "Пётр Иванов и жена его Анна Иванова, оба православные."
        for ext in (".txt",".md",".tsv"):
            clear, = extract(formula,ext)
            self.assertTrue(clear["explicit_wife"])
            for warning in ("Не подтверждено.","Поправка: это не отец"):
                row, = extract(formula+"\n"+warning,ext)
                self.assertTrue(row["review"])
                self.assertEqual(row["spouse"],"")
                self.assertFalse(row.get("explicit_wife"))
                self.assertEqual(row["end_line"],2)

    def test_uncertain_tables(self):
        for heading in ("Отец?","Предполагаемый отец","Гипотеза","Вероятный отец"):
            row, = extract(f"ФИО,Год рождения,{heading}\n{NAME},1891,{FATHER}","csv")
            self.assertTrue(row["review"])
            self.assertFalse(row["father"] or row["birth"])
        table = f"| ФИО | Отец |\n| --- | --- |\n| {NAME} | {FATHER} |\n\nПоправка: это не отец."
        row, = extract(table,"md")
        self.assertTrue(row["review"])
        self.assertEqual((row["father"],row["end_line"]),("",5))
        row, = extract(f"ФИО,Отец,Статус\n{NAME},{FATHER},отклонено","csv")
        self.assertTrue(row["review"])
        self.assertFalse(row["father"])

    def test_formula_in_uncertain_table_is_not_a_standalone_record(self):
        quote = "Пётр Иванов и жена его Анна Иванова, оба православные."
        for text,ext in ((f"| ФИО | Гипотеза |\n| --- | --- |\n| {NAME} | {quote} |","md"),
                         (f"ID\tГипотеза\n1\t{quote}","tsv"),
                         (f"ФИО\tВозможная жена\n{NAME}\t{quote}","tsv")):
            self.assertFalse(any(not row["review"] or row.get("explicit_wife") for row in extract(text,ext)))

    def test_external_rejection(self):
        for prefix in ("Не подтверждено:", "Отклонённая гипотеза:", "Пример:"):
            text = prefix+"\n\nПётр Иванов и жена его Анна Иванова, оба православные."
            for ext in ("txt","tsv","md"):
                self.assertFalse(any(not row["review"] for row in extract(text,ext)))
        for text in ("ФИО,Жена\nПётр Иванов,Анна Иванова\nНе подтверждено,",
                     "ФИО,Жена\nОтклонено,\nПётр Иванов,Анна Иванова"):
            self.assertFalse(any(not row["review"] for row in extract(text,"csv")))

    def test_explicit_narrative(self):
        for phrase,date in (("родился в 1891 году в селе.", "1891"),
                            (", 1891 года рождения, жил в селе.", "1891"),
                            ("родился 12 января 1891 года в селе.", "1891-01-12")):
            row, = extract(NAME+" "+phrase,".md")
            self.assertEqual(row["birth"],date)
            self.assertFalse(row["review"])
        for phrase in ("родился около 1891 года.", "родился в 1891–1893 году.",
                       "родился в 1891 году, возможно.", "родился 31 февраля 1891 года.",
                       "родился в 1891 или 1892 году.", "родился в 1891. Это ошибка."):
            self.assertFalse(any(not row["review"] for row in extract(NAME+" "+phrase,"txt")))

    def test_rejected_block_and_second_year(self):
        text = ("Не подтверждено:\nПётр Иванов и жена его Анна Иванова, оба православные.\n"
                "Пётр Сидоров и жена его Анна Сидорова, оба православные.")
        self.assertFalse(any(not row['review'] for row in extract(text,"txt")))
        for tail in ("по другой версии в 1893 году.", "умер в 1890 году.", "по другим данным позднее."):
            row, = extract("Пётр Иванов родился в 1892 году, "+tail,"md")
            self.assertTrue(row["review"])
