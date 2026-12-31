"""The calls of the generic CSV lab importer that the recorder records (importer.py): the files of the importer's own
tests, a case for each thing that decides how a spreadsheet is read, and a thousand made-up files. All made up.

A file's content is text (written as UTF-8), bytes, [(piece, times)] for a long one, a Fixture of tests/fixtures, or None
for a name in the upload with no file behind it."""
import collections, random

SEED, COUNT = 1383, 1000   # the made-up files (corpus)

Fixture = collections.namedtuple("Fixture", "path")
Case = collections.namedtuple("Case", "id call files request")

# (call, name, files, the choices): what the importer's tests give it
TESTS = [
    ('detect', "Detect.close_miss_offers_mapper-1", {'x.csv': 'When,Test,Value\n'}, {}),
    ('detect', "Detect.fuller_header_scores_higher-1", {'b.csv': 'Date,Test,Value,Unit,Reference range,Flag\n'}, {}),
    ('detect', "Detect.fuller_header_scores_higher-2", {'a.csv': 'Date,Test,Value\n'}, {}),
    ('detect', "Detect.lab_layouts_score-1", {'us_comma.csv': Fixture('csv/us_comma.csv')}, {}),
    ('detect', "Detect.lab_layouts_score-2", {'european_semicolon.csv': Fixture('csv/european_semicolon.csv')}, {}),
    ('detect', "Detect.lab_layouts_score-3", {'tab_iso.tsv': Fixture('csv/tab_iso.tsv')}, {}),
    ('detect', "Detect.lab_layouts_score-4", {'excel_utf16.txt': Fixture('csv/excel_utf16.txt')}, {}),
    ('detect', "Detect.lab_layouts_score-5", {'ambiguous_dates.csv': Fixture('csv/ambiguous_dates.csv')}, {}),
    ('detect', "Detect.not_labs-1", {'not_labs.csv': Fixture('csv/not_labs.csv')}, {}),
    ('detect', "Detect.not_labs-2", {'odd_headers.csv': Fixture('csv/odd_headers.csv')}, {}),
    ('detect', "Detect.not_labs-3", {}, {}),
    ('detect', "Detect.not_labs-4", {'notes.md': 'Date,Test,Value\n'}, {}),
    ('detect', "Detect.reads_only_the_start-1", {'big.csv': [('Date,Test,Value,Unit\n', 1), ('2025-01-01,Sodium,140,mmol/L\n', 200000)]}, {}),
    ('detect', "Detect.utf16_astral_cut_by_the_16_kb_detection_read-1", {'u16-utf-16-le.csv': [(b'\xff\xfeD\x00a\x00t\x00e\x00,\x00T\x00e\x00s\x00t\x00,\x00V\x00a\x00l\x00u\x00e\x00,\x00U\x00n\x00i\x00t\x00\n', 1), (b'\x00x', 8157), (b'\x00\n', 1), (b'\x002\x000\x002\x005\x00-\x000\x003\x00-\x001\x004\x00,\x00=\xd8\xe2\xdf \x00f\x00i\x00c\x00t\x00i\x00o\x00n\x00a\x00l\x00,\x001\x004\x00.\x002\x00,\x00g\x00/\x00d\x00L\x00\n', 50), (b'\x00', 1)]}, {}),
    ('detect', "Detect.utf16_astral_cut_by_the_16_kb_detection_read-2", {'u16-utf-16-be.csv': [(b'\xfe\xff\x00D\x00a\x00t\x00e\x00,\x00T\x00e\x00s\x00t\x00,\x00V\x00a\x00l\x00u\x00e\x00,\x00U\x00n\x00i\x00t\x00\n', 1), (b'\x00x', 8157), (b'\x00\n', 1), (b'\x002\x000\x002\x005\x00-\x000\x003\x00-\x001\x004\x00,\xd8=\xdf\xe2\x00 \x00f\x00i\x00c\x00t\x00i\x00o\x00n\x00a\x00l\x00,\x001\x004\x00.\x002\x00,\x00g\x00/\x00d\x00L\x00\n', 50)]}, {}),
    ('detect', "Detect.utf8_accented_cut_by_the_16_kb_detection_read-1", {'de.csv': [('Date,Test,Value,Unit\nxxxxxxxxxxx\n', 1), ('2025-03-14,H\xe4moglobin (fiktiv),14.2,g/dL\n', 600)]}, {}),
    ('refusal', "Refusal.a_character_the_16_kb_read_cuts-1", {'de.csv': [('Datum,Pr\xfcfung,Wert\nxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\n', 1), ('2025-03-14,H\xe4moglobin (fiktiv),14.2\n', 600)]}, {}),
    ('refusal', "Refusal.a_character_the_16_kb_read_cuts-2", {'u16.csv': [(b'\xff\xfeD\x00a\x00t\x00e\x00,\x00L\x00a\x00b\x00 \x00t\x00e\x00s\x00t\x00,\x00N\x00u\x00m\x00b\x00e\x00r\x00\n', 1), (b'\x00x', 8168), (b'\x00\n', 1), (b'\x005\xd8\xd4\xdd \x00(\x00f\x00i\x00c\x00t\x00i\x00o\x00n\x00a\x00l\x00)\x00,\x001\x00,\x002\x00\n', 50), (b'\x00', 1)]}, {}),
    ('refusal', "Refusal.a_long_file_name_is_cut-1", {'folder/nnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnn end.csv': 'When,What\n1,2\n'}, {}),
    ('refusal', "Refusal.a_spreadsheet_that_cant_be_decoded-1", {'odd.csv': b'\xff\xfe\x00\xd8A\x00,\x00'}, {}),
    ('refusal', "Refusal.a_spreadsheet_with_no_column_names-1", {'blank.csv': '\n\n,,,\n'}, {}),
    ('refusal', "Refusal.never_what_one_needs_alone-1", {'labs.csv': 'Date,Test,Value\n2025-03-14,A,1\n'}, {}),
    ('refusal', "Refusal.only_spreadsheets-1", {'a.csv': 'Date,Lab test,Number,Unit\n2025-03-14,Hemoglobin (fictional),14.2,g/dL\n', 'b.pdf': '%PDF-1.4 not records'}, {}),
    ('refusal', "Refusal.only_spreadsheets-2", {'a.csv': 'Date,Lab test,Number,Unit\n2025-03-14,Hemoglobin (fictional),14.2,g/dL\n', '._a.csv': b'\x00\x05\x16\x07Mac OS X        \x00\x02\x00\x00'}, {}),
    ('refusal', "Refusal.several_spreadsheets_said_once-1", {'e.csv': 'When,What\n1,2\n', 'd.csv': 'When,What\n1,2\n', 'c.csv': 'When,What\n1,2\n', 'b.csv': 'When,What\n1,2\n', 'a.csv': 'When,What\n1,2\n'}, {}),
    ('refusal', "Refusal.several_spreadsheets_said_once-2", {'d.csv': 'When,What\n1,2\n', 'c.csv': 'When,What\n1,2\n', 'b.csv': 'When,What\n1,2\n', 'a.csv': 'When,What\n1,2\n'}, {}),
    ('refusal', "Refusal.the_columns_found_are_cut-1", {'wide.csv': 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA,Col 2,Col 3,Col 4,Col 5,Col 6,Col 7,Col 8,Col 9,Col 10,Col 11,Col 12,Col 13,Col 14,\n1,1,1,1,1,1,1,1,1,1,1,1,1,1,1\n'}, {}),
    ('refusal', "Refusal.the_columns_it_lacks_and_has-1", {'lab 1383.csv': 'Date,Lab test,Number,Unit\n2025-03-14,Hemoglobin (fictional),14.2,g/dL\n'}, {}),
    ('refusal', "Refusal.the_columns_it_lacks_and_has-2", {'lab 1383.csv': 'Drawn on,Lab test,Number,Unit\n2025-03-14,Hemoglobin (fictional),14.2,g/dL\n'}, {}),
    ('refusal', "Refusal.the_columns_it_lacks_and_has-3", {'lab 1383.csv': 'When,What,How much\n2025-03-14,Hemoglobin (fictional),14.2,g/dL\n'}, {}),
    ('detect', "Refusal.the_columns_it_lacks_and_has-1", {'x.csv': 'Date,Lab test,Number,Unit\n2025-03-14,A,1,g/dL\n'}, {}),
    ('refusal', "Refusal.the_rest_counted_not_read-1", {'s00.csv': 'When,What\n1,2\n', 's01.csv': 'When,What\n1,2\n', 's02.csv': 'When,What\n1,2\n', 's03.csv': 'When,What\n1,2\n', 's04.csv': 'When,What\n1,2\n', 's05.csv': 'When,What\n1,2\n', 's06.csv': 'When,What\n1,2\n', 's07.csv': 'When,What\n1,2\n', 's08.csv': 'When,What\n1,2\n', 's09.csv': 'When,What\n1,2\n', 's10.csv': 'When,What\n1,2\n', 's11.csv': 'When,What\n1,2\n', 's12.csv': 'When,What\n1,2\n', 's13.csv': 'When,What\n1,2\n', 's14.csv': 'When,What\n1,2\n', 's15.csv': 'When,What\n1,2\n', 's16.csv': 'When,What\n1,2\n', 's17.csv': 'When,What\n1,2\n', 's18.csv': 'When,What\n1,2\n', 's19.csv': 'When,What\n1,2\n', 's20.csv': 'When,What\n1,2\n', 's21.csv': 'When,What\n1,2\n', 's22.csv': 'When,What\n1,2\n', 's23.csv': 'When,What\n1,2\n', 's24.csv': 'When,What\n1,2\n', 's25.csv': 'When,What\n1,2\n', 's26.csv': 'When,What\n1,2\n', 's27.csv': 'When,What\n1,2\n', 's28.csv': 'When,What\n1,2\n', 's29.csv': 'When,What\n1,2\n', 's30.csv': 'When,What\n1,2\n', 's31.csv': 'When,What\n1,2\n', 's32.csv': 'When,What\n1,2\n', 's33.csv': 'When,What\n1,2\n', 's34.csv': 'When,What\n1,2\n', 's35.csv': 'When,What\n1,2\n', 's36.csv': 'When,What\n1,2\n', 's37.csv': 'When,What\n1,2\n', 's38.csv': 'When,What\n1,2\n', 's39.csv': 'When,What\n1,2\n', 's40.csv': 'When,What\n1,2\n', 's41.csv': 'When,What\n1,2\n', 's42.csv': 'When,What\n1,2\n', 's43.csv': 'When,What\n1,2\n', 's44.csv': 'When,What\n1,2\n', 's45.csv': 'When,What\n1,2\n', 's46.csv': 'When,What\n1,2\n', 's47.csv': 'When,What\n1,2\n', 's48.csv': 'When,What\n1,2\n', 's49.csv': 'When,What\n1,2\n'}, {}),
    ('refusal', "Refusal.what_isnt_seen_is_left_out-1", {'a\u202egpj.csv': 'When,\u202eWhat\x1b\u2066\n1,2\n'}, {}),
    ('refusal', "Refusal.what_isnt_seen_is_left_out-2", {'b.csv': '\u202e,\x1b\x85,\u2028\n'}, {}),
    ('parse', "Refusal.what_isnt_seen_is_left_out-1", {'us_comma.csv': Fixture('csv/us_comma.csv')}, {}),
    ('parse', "Refusal.what_isnt_seen_is_left_out-2", {'european_semicolon.csv': Fixture('csv/european_semicolon.csv')}, {}),
    ('parse', "Refusal.what_isnt_seen_is_left_out-3", {'tab_iso.tsv': Fixture('csv/tab_iso.tsv')}, {}),
    ('parse', "Values.one_sided_ranges-1", {'edges.csv': 'Date,Test,Value,Unit,Reference range\n2025-03-14,LDL Cholesterol,100,mg/dL,<100\n2025-03-15,LDL Cholesterol,100,mg/dL,<=100\n2025-03-16,LDL Cholesterol,100,mg/dL,up to 100\n2025-03-17,LDL Cholesterol,100,mg/dL,less than 100\n2025-03-14,eGFR,60,mL/min,>60\n2025-03-15,eGFR,60,mL/min,>= 60\n2025-03-16,eGFR,<=60,mL/min,>60\n'}, {}),
    ('parse', "Values.the_review_shows_what_was_skipped-1", {'n.csv': 'Date,Test,Value,Einheit\n2025-01-01,Potassium,4.4,mmol/L\n'}, {}),
    ('parse', "UnlistedCodes.a_urine_test_is_never_the_blood_test_of_its_name-1", {'labs.csv': 'Date,Test,Result,Units,LOINC\n2026-03-01,Potassium,60,mmol/d,2829-0\n2026-03-02,Glucose,100,mg/dL,2350-7\n2026-03-03,Glucose,Negative,,2350-7\n2026-03-01,Creatinine,120,mg/dL,2161-8\n2026-03-02,Creatinine,0.9,mg/dL,2160-0\n2026-03-03,Glucose,92,mg/dL,2345-7\n2026-03-01,Gluc Ser/Pl,95,mg/dL,2345-7\n2026-03-02,Potassium,4.1,mmol/L,\n2026-03-03,Microalbumin,12,mg/L,14957-5\n'}, {}),
    ('parse', "UnlistedCodes.spellings_of_a_listed_lab_under_one_code_are_one_series-1", {'labs.csv': 'Date,Test,Result,Units,LOINC\n2026-03-01,Creatinine,120,mg/dL,2161-8\n2026-03-02,CREATININE,118,mg/dL,2161-8\n2026-03-03,HGB,13.1,g/dL,20509-6\n2026-03-01,Hemoglobin,13.4,g/dL,20509-6\n2026-03-02,Glucose,100,mg/dL,5792-7\n2026-03-03,GLUCOSE,250,mg/dL,5792-7\n'}, {}),
    ('parse', "NonAsciiDigits.a_urine_panels_results_keep_their_own_charts-1", {'u.csv': 'Date,Panel,Test,Value,Unit,LOINC\n2026-03-01,CMP,Glucose,95,mg/dL,\n2026-03-08,Urinalysis,Glucose,250,mg/dL,\n2026-03-08,Urinalysis,Glucose,Negative,,\n2026-03-08,Urine,Creatinine,0.9,mg/dL,2160-0\n'}, {}),
    ('parse', "NonAsciiDigits.a_value_in_other_digits_is_not_charted_as_a_number-1", {'v.csv': 'Date,Test,Value\n2025-03-14,A,\u0661\u0662\n2025-03-15,A,7\n'}, {}),
    ('parse', "EveryTextResult.more_than_fifty_text_results_of_a_test_are_all_kept-1", {'dipsticks.csv': [('Date,Test,Result,Units,Reference Range,Flag,Panel\n2020-01-01,Urine Ketones,Negative,,,,Urinalysis\n2020-01-08,Urine Ketones,Negative,,,,Urinalysis\n2020-01-15,Urine Ketones,Negative,,,,Urinalysis\n2020-01-22,Urine Ketones,Negative,,,,Urinalysis\n2020-01-29,Urine Ketones,Negative,,,,Urinalysis\n2020-02-05,Urine Ketones,Negative,,,,Urinalysis\n2020-02-12,Urine Ketones,Negative,,,,Urinalysis\n2020-02-19,Urine Ketones,Negative,,,,Urinalysis\n2020-02-26,Urine Ketones,Negative,,,,Urinalysis\n2020-03-04,Urine Ketones,Negative,,,,Urinalysis\n2020-03-11,Urine Ketones,Negative,,,,Urinalysis\n2020-03-18,Urine Ketones,Negative,,,,Urinalysis\n2020-03-25,Urine Ketones,Negative,,,,Urinalysis\n2020-04-01,Urine Ketones,Negative,,,,Urinalysis\n2020-04-08,Urine Ketones,Negative,,,,Urinalysis\n2020-04-15,Urine Ketones,Negative,,,,Urinalysis\n2020-04-22,Urine Ketones,Negative,,,,Urinalysis\n2020-04-29,Urine Ketones,Negative,,,,Urinalysis\n2020-05-06,Urine Ketones,Negative,,,,Urinalysis\n2020-05-13,Urine Ketones,Negative,,,,Urinalysis\n2020-05-20,Urine Ketones,Negative,,,,Urinalysis\n2020-05-27,Urine Ketones,Negative,,,,Urinalysis\n2020-06-03,Urine Ketones,Negative,,,,Urinalysis\n2020-06-10,Urine Ketones,Negative,,,,Urinalysis\n2020-06-17,Urine Ketones,Negative,,,,Urinalysis\n2020-06-24,Urine Ketones,Negative,,,,Urinalysis\n2020-07-01,Urine Ketones,Negative,,,,Urinalysis\n2020-07-08,Urine Ketones,Negative,,,,Urinalysis\n2020-07-15,Urine Ketones,Negative,,,,Urinalysis\n2020-07-22,Urine Ketones,Negative,,,,Urinalysis\n2020-07-29,Urine Ketones,Negative,,,,Urinalysis\n2020-08-05,Urine Ketones,Negative,,,,Urinalysis\n2020-08-12,Urine Ketones,Negative,,,,Urinalysis\n2020-08-19,Urine Ketones,Negative,,,,Urinalysis\n2020-08-26,Urine Ketones,Negative,,,,Urinalysis\n2020-09-02,Urine Ketones,Negative,,,,Urinalysis\n2020-09-09,Urine Ketones,Negative,,,,Urinalysis\n2020-09-16,Urine Ketones,Negative,,,,Urinalysis\n2020-09-23,Urine Ketones,Negative,,,,Urinalysis\n2020-09-30,Urine Ketones,Negative,,,,Urinalysis\n2020-10-07,Urine Ketones,Negative,,,,Urinalysis\n2020-10-14,Urine Ketones,Negative,,,,Urinalysis\n2020-10-21,Urine Ketones,Negative,,,,Urinalysis\n2020-10-28,Urine Ketones,Negative,,,,Urinalysis\n2020-11-04,Urine Ketones,Negative,,,,Urinalysis\n2020-11-11,Urine Ketones,Negative,,,,Urinalysis\n2020-11-18,Urine Ketones,Negative,,,,Urinalysis\n2020-11-25,Urine Ketones,Negative,,,,Urinalysis\n2020-12-02,Urine Ketones,Negative,,,,Urinalysis\n2020-12-09,Urine Ketones,Negative,,,,Urinalysis\n2020-12-16,Urine Ketones,Negative,,,,Urinalysis\n2020-12-23,Urine Ketones,Negative,,,,Urinalysis\n2020-12-30,Urine Ketones,Negative,,,,Urinalysis\n2021-01-06,Urine Ketones,Negative,,,,Urinalysis\n2021-01-13,Urine Ketones,Negative,,,,Urinalysis\n2021-01-20,Urine Ketones,Negative,,,,Urinalysis\n2021-01-27,Urine Ketones,Negative,,,,Urinalysis\n2021-02-03,Urine Ketones,Negative,,,,Urinalysis\n2021-02-10,Urine Ketones,Negative,,,,Urinalysis\n2021-02-17,Urine Ketones,Negative,,,,Urinalysis\n', 1)]}, {}),
    ('parse', "Dates.ambiguous_dates_warned-1", {'ambiguous_dates.csv': Fixture('csv/ambiguous_dates.csv')}, {}),
    ('parse', "Dates.dotted_dates_day_first-1", {'d.csv': 'Date;Test;Value\n03.04.2025;A;1\n'}, {}),
    ('parse', "Dates.file_settles_day_or_month_first-1", {'us.csv': 'Date,Test,Value\n03/04/2025,A,1\n03/14/2025,A,2\n'}, {}),
    ('parse', "Dates.file_settles_day_or_month_first-2", {'eu.csv': 'Date,Test,Value\n03/04/2025,A,1\n14/03/2025,A,2\n'}, {}),
    ('parse', "Dates.iso_forms-1", {'d.csv': 'Date,Test,Value\n2025-03-14,A,1\n2025/03/15 07:05,A,2\n20250316,A,3\n2025-03-17T08:00:00Z,A,4\n2025-03-18 08:00:00+0100,A,5\n'}, {}),
    ('parse', "Dates.mixed_orders_skip_the_unclear-1", {'m.csv': 'Date,Test,Value\n14/03/2025,A,1\n03/14/2025,A,2\n05/06/2025,A,3\n'}, {}),
    ('parse', "Dates.month_names_and_time_column-1", {'excel_utf16.txt': Fixture('csv/excel_utf16.txt')}, {}),
    ('parse', "Dates.month_names_and_time_column-2", {'t.csv': 'Date,Time,Test,Value\n14 March 2025,2:30 PM,A,1\n'}, {}),
    ('parse', "Keys.changed_value_new_key-1", {'a.csv': 'Date,Test,Value\n2025-01-01,A,1\n'}, {}),
    ('parse', "Keys.changed_value_new_key-2", {'b.csv': 'Date,Test,Value\n2025-01-01,A,1.5\n'}, {}),
    ('parse', "Keys.duplicate_rows_kept_once-1", {'d.csv': 'Date,Test,Value\n2025-01-01,A,1\n2025-01-01, a ,1\n'}, {}),
    ('parse', "Keys.extended_file_keeps_old_keys-1", {'a.csv': 'Date,Test,Value,Unit\n2025-01-01,A,1,mg\n'}, {}),
    ('parse', "Keys.extended_file_keeps_old_keys-2", {'b.csv': 'Date,Test,Value,Unit\n2025-01-01,A,1,mg\n2025-01-01,B,2,mg\n2025-02-01,A,3,mg\n'}, {}),
    ('parse', "Keys.loinc_series_key-1", {'l.csv': 'Date,Test,Value,Unit,LOINC Code\n2025-01-01,Hemoglobin,14,g/dL,718-7\n'}, {}),
    ('parse', "Keys.reordered_file_with_other_delimiter_same_keys-1", {'a.csv': 'Date,Test,Value,Unit,Panel\n2025-03-14,Hemoglobin,12.9,g/dL,CBC\n2025-03-14,Platelet Count,250,K/uL,CBC\n2025-04-02,CRP,<5,mg/L,\n2025-04-02,Urine Protein,Negative,,\n'}, {}),
    ('parse', "Keys.reordered_file_with_other_delimiter_same_keys-2", {'export/b.csv': 'Panel;Units;Result;Analyte;Collected;Notes\n;;Negative;  URINE PROTEIN ;04/02/2025;x\n;mg/L;<5;  CRP ;04/02/2025;x\nCBC;K/uL;250;  PLATELET COUNT ;03/14/2025;x\nCBC;g/dL;12.9;  HEMOGLOBIN ;03/14/2025;x\n'}, {}),
    ('parse', "Keys.series_of_one_code_have_keys_of_their_own-1", {'k.csv': 'Date,Test,Value,Unit,LOINC\n2025-01-01,Hemoglobin,13,g/dL,718-7\n2025-01-02,Hemoglobin,8,mmol/L,718-7\n2025-01-03,Hemoglobin,13.5,g/dL,\n2025-01-01,Urine Creat,120,mg/dL,2161-8\n2025-01-02,Creat Urine,118,mg/dL,2161-8\n2025-01-01,Zorb,1,U,\n2025-01-02,ZORB,2,U,\n2025-01-01,Sodium,140,mmol/L,\n'}, {}),
    ('parse', "Layouts.a_comma_is_read_as_the_file_shows-1", {'n.tsv': 'Date\tTest\tValue\tUnits\tReference Range\n2025-01-01\tVitamin B12\t1,250\tpg/mL\t200 - 1,100\n2025-01-01\tHemoglobin\t14.2\tg/dL\t\n'}, {}),
    ('parse', "Layouts.a_comma_is_read_as_the_file_shows-2", {'n.tsv': 'Date\tTest\tValue\tUnits\tReference Range\n2025-01-01\tVitamin B12\t1,250\tpg/mL\t200 - 1,100\n2025-01-01\tPotassium\t4\tmmol/L\t3.5 - 5.1\n'}, {}),
    ('parse', "Layouts.a_comma_is_read_as_the_file_shows-3", {'n.tsv': 'Date\tTest\tValue\tUnits\tReference Range\n2025-01-01\tVitamin B12\t1,250\tpg/mL\t200 - 1,100\n2025-01-01\tFerritin\t1,234.5\tng/mL\t\n'}, {}),
    ('parse', "Layouts.a_comma_is_read_as_the_file_shows-4", {'n.tsv': 'Date\tTest\tValue\tUnits\tReference Range\n2025-01-01\tVitamin B12\t1,250\tpg/mL\t0,2 - 1,1\n2025-01-01\tPotassium\t4\tmmol/L\t\n'}, {}),
    ('parse', "Layouts.a_comma_is_read_as_the_file_shows-5", {'n.tsv': 'Date\tTest\tValue\tUnits\tReference Range\n2025-01-01\tVitamin B12\t1,250\tpg/mL\t\n2025-01-01\tFerritin\t1.234,5\tng/mL\t\n'}, {}),
    ('parse', "Layouts.a_comma_is_read_as_the_file_shows-6", {'n.tsv': 'Date\tTest\tValue\tUnits\tReference Range\n2025-01-01\tVitamin B12\t1,250\tpg/mL\t\n2025-01-01\tCRP\t<0,500\tmg/L\t\n'}, {}),
    ('parse', "Layouts.a_comma_is_read_as_the_file_shows-7", {'n.tsv': 'Date\tTest\tValue\tUnits\tReference Range\n2025-01-01\tVitamin B12\t1,250\tpg/mL\t\n2025-01-01\tSodium\t140\tmmol/L\t\n'}, {}),
    ('parse', "Layouts.a_comma_is_read_as_the_file_shows-8", {'n.tsv': 'Date\tTest\tValue\tUnits\tReference Range\n2025-01-01\tVitamin B12\t1,250\tpg/mL\t\n2025-01-01\tTSH\t2.345\tmU/L\t\n'}, {}),
    ('parse', "Layouts.a_comma_is_read_as_the_file_shows-9", {'n.tsv': 'Date\tTest\tValue\tUnits\tReference Range\n2025-01-01\tVitamin B12\t1,250\tpg/mL\t\n2025-01-01\tHemoglobin\t14.2\tg/dL\t13,5 - 17,5\n'}, {}),
    ('parse', "Layouts.a_comma_is_read_as_the_file_shows-10", {'s.csv': 'Date;Test;Value;Low;High\n2025-01-01;Platelets;1,250;150;400\n2025-01-01;Potassium;4;3.5;5.1\n'}, {}),
    ('parse', "Layouts.a_comment_doesnt_say_what_a_comma_is-1", {'n.csv': 'Date;Test;Value;Unit;Range\n2025-02-01;TSH;2,345;mU/l;\n2025-02-01;Kalium;4,1;mmol/l;\n2025-02-01;Befund;12.03. nicht auswertbar;;\n'}, {}),
    ('parse', "Layouts.a_comment_doesnt_say_what_a_comma_is-2", {'n.csv': 'Date;Test;Value;Unit;Range\n2025-02-01;TSH;2,345;mU/l;\n2025-02-01;Kalium;4,1 mmol/l;;\n2025-02-01;Befund;1.5 of 3;;\n'}, {}),
    ('parse', "Layouts.a_comment_doesnt_say_what_a_comma_is-3", {'n.csv': 'Date;Test;Value;Unit;Range\n2025-02-01;TSH;2,345;mU/l;\n2025-02-01;Kalium;4,1 H;mmol/l;\n2025-02-01;Befund;2.5 siehe Text;mg/l;\n'}, {}),
    ('parse', "Layouts.a_comment_doesnt_say_what_a_comma_is-4", {'n.csv': 'Date;Test;Value;Unit;Range\n2025-02-01;TSH;2,345;mU/l;\n2025-02-01;Befund;4,1 siehe Text;;\n'}, {}),
    ('parse', "Layouts.a_critical_flag_is_kept_on_the_result_and_its_row-1", {'c.csv': 'Date,Test,Value,Unit,Range,Flag\n2025-01-01,RDW,19.0,%,11.0-15.0,Critical High\n2025-01-01,MCH,12.0,pg,27.0-33.0,LL\n'}, {}),
    ('parse', "Layouts.a_flag_that_says_no_way_is_kept-1", {'a.csv': 'Date,Test,Value,Unit,Range,Flag\n2025-01-01,RDW,13.1,%,11.0-15.0,A\n2025-01-01,MCH,35.0,pg,27.0-33.0,A\n2025-01-01,MCV,70,fL,80-100,Abnormal\n2025-01-01,Fibrinogen,300,mg/dL,,AA\n2025-01-01,Neutrophils,58,%,40-74,Critical\n2025-01-01,Basophils,1,%,0-2,Alert\n2025-01-01,MPV,9.9,fL,7.5-12.5,N\n2025-01-01,Eosinophils,9,%,0-6,Normal\n2025-01-01,Urine culture,Positive,,,A\n'}, {}),
    ('parse', "Layouts.a_range_in_brackets_is_read_and_one_unread_said-1", {'n.csv': 'Date,Test,Value,Range\n2025-01-01,Potassium,4.4,adult 3.5-5.1\n'}, {}),
    ('parse', "Layouts.a_range_in_brackets_is_read_and_one_unread_said-2", {'n.tsv': 'Date\tTest\tValue\tRange\n2025-01-01\tPlatelets\t1,250\t(150.0-400.0)\n'}, {}),
    ('parse', "Layouts.a_status_or_a_patients_column_not_read_is_said-1", {'n.csv': 'Date,Test,Value,Result Status\n2025-01-01,Potassium,4.4,Final\n2025-01-02,Potassium,9.9,Corrected\n2025-01-03,Potassium,4.5,Not cancelled\n'}, {}),
    ('parse', "Layouts.a_status_or_a_patients_column_not_read_is_said-2", {'n.csv': 'Date,Test,Value,Status\n2025-01-01,Potassium,4.4,Final\n2025-01-02,Potassium,9.9,Cancelled - hemolyzed\n2025-01-03,Potassium,4.5,entered-in-error\n'}, {}),
    ('parse', "Layouts.a_status_or_a_patients_column_not_read_is_said-3", {'n.csv': 'Date,Test,Value,Order Status\n2025-01-01,Potassium,4.4,Final\n2025-01-02,Potassium,9.9,WITHDRAWN\n2025-01-03,Potassium,4.5,\n'}, {}),
    ('parse', "Layouts.a_status_or_a_patients_column_not_read_is_said-4", {'n.csv': 'Date,Test,Value,Patient Name,DOB\n2025-01-01,Potassium,4.4,Ann Roe,1970-01-01\n2025-01-02,Potassium,9.9,ann  roe,1970-01-01\n2025-01-03,Potassium,4.5,"Roe, Ann",1970-01-01\n'}, {}),
    ('parse', "Layouts.a_status_or_a_patients_column_not_read_is_said-5", {'n.csv': 'Date,Test,Value,Patient,MRN\n2025-01-01,Potassium,4.4,Ann Roe,\n2025-01-02,Potassium,9.9,Bob Poe,\n2025-01-03,Potassium,4.5,Ann Roe,\n'}, {}),
    ('parse', "Layouts.a_status_or_a_patients_column_not_read_is_said-6", {'n.csv': 'Date,Test,Value,Status,MRN\n2025-01-01,Potassium,4.4,Cancelled,17\n2025-01-02,Potassium,9.9,Final,18\n2025-01-03,Potassium,4.5,Final,17\n'}, {}),
    ('parse', "Layouts.a_status_or_a_patients_column_not_read_is_said-7", {'n.csv': 'Date,Test,Value,Urteil,Notiz,Comment\n2025-01-01,Potassium,4.4,ok,a,\n2025-01-02,Potassium,9.9,ok,b,cancelled\n2025-01-03,Potassium,4.5,ok,c,\n'}, {}),
    ('parse', "Layouts.a_status_or_a_patients_column_not_read_is_said-8", {'n.csv': 'Date,Test,Value,Status,Note,Empty\n2025-01-01,Potassium,4.4,Final,a,\n2025-01-02,Potassium,9.9,Final,b,\n2025-01-03,Potassium,4.5,Final,c,\n'}, {}),
    ('parse', "Layouts.a_status_or_a_patients_column_not_read_is_said-9", {'w.csv': [('Date,Test,Value,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra,Extra\n2025-01-01,Potassium,4.4', 1), (',x', 400), ('\n', 1)]}, {}),
    ('parse', "Layouts.a_status_or_a_patients_column_not_read_is_said-10", {'n.csv': 'Date,Test,Value,,\n2025-01-01,Potassium,4.4,a,1\n2025-01-02,Potassium,9.9,b,2\n2025-01-03,Potassium,4.5,c,3\n'}, {}),
    ('parse', "Layouts.a_status_or_a_patients_column_not_read_is_said-11", {'n.csv': 'Date,Test,Value,Notiz,\n2025-01-01,Potassium,4.4,a,1\n2025-01-02,Potassium,9.9,b,2\n2025-01-03,Potassium,4.5,c,3\n'}, {}),
    ('parse', "Layouts.a_status_or_a_patients_column_not_read_is_said-12", {'n.csv': 'Date,Test,Value,\n2025-01-01,Potassium,4.4,a\n2025-01-02,Potassium,9.9,b\n2025-01-03,Potassium,4.5,c\n'}, {}),
    ('parse', "Layouts.a_status_or_a_patients_column_not_read_is_said-13", {'n.csv': 'Date,Test,Value,Notiz\n2025-01-01,Potassium,4.4,a\n2025-01-02,Potassium,9.9,b\n2025-01-03,Potassium,4.5,c\n'}, {'mapping': {'n.csv': {'date': 'Date', 'test': 'Test', 'value': 'Value'}}}),
    ('parse', "Layouts.a_status_or_a_patients_column_not_read_is_said-14", {'n.csv': 'Date,Test,Value,Name\n2025-01-01,Potassium,4.4,Ann Roe\n2025-01-02,Potassium,9.9,Bob Poe\n2025-01-03,Potassium,4.5,Ann Roe\n'}, {}),
    ('parse', "Layouts.a_status_or_a_patients_column_not_read_is_said-15", {'n.csv': 'Date,Test,Value,Name\n2025-01-01,Potassium,4.4,Ann Roe\n2025-01-02,Potassium,9.9,Bob Poe\n2025-01-03,Potassium,4.5,Ann Roe\n'}, {'mapping': {'test': 'Test'}}),
    ('parse', "Layouts.a_value_not_fully_understood_is_kept_as_text-1", {'n.csv': 'Date,Test,Value,Unit,Range\n2025-01-01,Hemoglobin,1l.9,g/dL,13.5-17.5\n2025-01-02,Hemoglobin,14.2,g/dL,13.5-17.5\n'}, {}),
    ('parse', "Layouts.a_yes_in_an_abnormal_column_is_a_flag-1", {'y.csv': 'Date,Test,Value,Range,Abnormal\n2025-01-01,A,5,1-10,Y\n2025-01-01,B,5,1-10,Yes\n2025-01-01,C,12,1-10,yes\n2025-01-01,D,5,,TRUE\n2025-01-01,E,5,1-10,No\n2025-01-01,F,12,1-10,N\n2025-01-01,G,0.5,1-10,no\n'}, {}),
    ('parse', "Layouts.a_yes_in_an_abnormal_column_is_a_flag-2", {'y.csv': 'Date,Test,Value,Range,Out of range\n2025-01-01,A,5,1-10,Y\n2025-01-01,B,5,1-10,Yes\n2025-01-01,C,12,1-10,yes\n2025-01-01,D,5,,TRUE\n2025-01-01,E,5,1-10,No\n2025-01-01,F,12,1-10,N\n2025-01-01,G,0.5,1-10,no\n'}, {}),
    ('parse', "Layouts.flag_column_wins_and_words-1", {'f.csv': 'Date,Test,Value,Range,Flag\n2025-01-01,A,5,1-10,High\n2025-01-01,B,0.5,1-10,A\n2025-01-01,C,5,1-10,N\n2025-01-01,D,18.1 H,,\n'}, {}),
    ('parse', "Layouts.lab_column_in_detail-1", {'l.csv': 'Date,Test,Value,Performing Lab\n2025-01-01,A,1,Fictional Labs\n'}, {}),
    ('parse', "Layouts.many_bad_rows_fold_into_one_warning-1", {'b.csv': 'Date,Test,Value\n2025-01-01,A,\n2025-01-01,A,\n2025-01-01,A,\n2025-01-01,A,\n2025-01-01,A,\n2025-01-01,A,\n2025-01-01,A,\n2025-01-01,A,\n2025-01-01,A,\n2025-01-01,A,\n2025-01-01,A,\n2025-01-01,A,\n2025-01-01,A,1\n'}, {}),
    ('parse', "Layouts.no_thousands_after_a_leading_zero-1", {'points.csv': 'Date,Test,Value,Unit,Range,Low,High\n2025-02-01,Lipase,"0,500",U/L,"","",""\n2025-02-02,Lipase,"0,05",U/L,"","",""\n2025-02-03,Lipase,"1,250",U/L,"","",""\n2025-02-04,Lipase,"12,500",U/L,"","",""\n2025-03-01,Lipase,"5",U/L,"<0,500","",""\n2025-03-02,Lipase,"5",U/L,"<0,05","",""\n2025-03-03,Lipase,"5",U/L,"<1,250","",""\n2025-03-04,Lipase,"5",U/L,"<12,500","",""\n2025-04-01,Lipase,"5",U/L,"","","0,500"\n2025-04-02,Lipase,"5",U/L,"","","0,05"\n2025-04-03,Lipase,"5",U/L,"","","1,250"\n2025-04-04,Lipase,"5",U/L,"","","12,500"\n2025-05-01,Potassium,"4.2",U/L,"3.5 - 5.1","",""\n'}, {}),
    ('parse', "Layouts.no_thousands_after_a_leading_zero-2", {'semicolons.csv': 'Date;Test;Value;Unit;Range;Low;High\n2025-02-01;Lipase;0,500;U/L;;;\n2025-02-02;Lipase;0,05;U/L;;;\n2025-02-03;Lipase;1,250;U/L;;;\n2025-02-04;Lipase;12,500;U/L;;;\n2025-03-01;Lipase;5;U/L;<0,500;;\n2025-03-02;Lipase;5;U/L;<0,05;;\n2025-03-03;Lipase;5;U/L;<1,250;;\n2025-03-04;Lipase;5;U/L;<12,500;;\n2025-04-01;Lipase;5;U/L;;;0,500\n2025-04-02;Lipase;5;U/L;;;0,05\n2025-04-03;Lipase;5;U/L;;;1,250\n2025-04-04;Lipase;5;U/L;;;12,500\n'}, {}),
    ('parse', "Layouts.no_thousands_after_a_leading_zero-3", {'quoted.csv': 'Date,Test,Value,Unit,Range,Low,High\n2025-02-01,Lipase,"0,500",U/L,"","",""\n2025-02-02,Lipase,"0,05",U/L,"","",""\n2025-02-03,Lipase,"1,250",U/L,"","",""\n2025-02-04,Lipase,"12,500",U/L,"","",""\n2025-03-01,Lipase,"5",U/L,"<0,500","",""\n2025-03-02,Lipase,"5",U/L,"<0,05","",""\n2025-03-03,Lipase,"5",U/L,"<1,250","",""\n2025-03-04,Lipase,"5",U/L,"<12,500","",""\n2025-04-01,Lipase,"5",U/L,"","","0,500"\n2025-04-02,Lipase,"5",U/L,"","","0,05"\n2025-04-03,Lipase,"5",U/L,"","","1,250"\n2025-04-04,Lipase,"5",U/L,"","","12,500"\n'}, {}),
    ('parse', "Layouts.one_test_in_two_units-1", {'u.csv': 'Date,Test,Value,Unit\n2025-01-01,Glucose,95,mg/dL\n2025-02-01,Glucose,100,mg/dL\n2025-03-01,Glucose,5.4,mmol/L\n'}, {}),
    ('parse', "Layouts.quoted_decimal_commas_in_comma_file-1", {'q.csv': 'Date,Test,Value,Unit,Range\n2025-02-01,Potassium,"3,2",mmol/L,"3,5 - 5,1"\n'}, {}),
    ('parse', "Layouts.several_files_and_duplicates-1", {'a/one.csv': 'Date,Test,Value\n2025-01-01,A,1\n2025-01-02,A,2\n', 'b/two.csv': 'Date,Test,Value\n2025-01-02,A,2\n2025-01-03,A,3\n', 'b/readme.csv': 'Name,Email\n'}, {}),
    ('parse', "Layouts.tab_and_bom-1", {'t.tsv': '\ufeffDate\tAnalyte\tResult\tUOM\tRef Range\n2025-02-01\tWBC\t11,4\tK/uL\t4,0 - 11,0\n'}, {}),
    ('parse', "Layouts.two_columns_for_one_part_are_said-1", {'n.csv': 'Name,Date,Test,Result\nAnn Roe,2025-01-01,Potassium,4.4\n'}, {}),
    ('parse', "Layouts.two_columns_for_one_part_are_said-2", {'n.csv': 'Date,Test,Result,Value\n2025-01-01,Potassium,Normal,4.4\n'}, {}),
    ('parse', "Layouts.two_columns_for_one_part_are_said-3", {'n.csv': 'Date Reported,Date Collected,Test,Value\n2025-01-09,2025-01-04,Potassium,4.4\n'}, {}),
    ('parse', "Layouts.two_columns_for_one_part_are_said-4", {'n.csv': 'Date,Test,Value,Unit,Normal,Ref Range\n2025-01-01,Potassium,4.4,mmol/L,Yes,3.5-5.1\n'}, {}),
    ('parse', "Layouts.two_columns_for_one_part_are_said-5", {'n.csv': 'Date,Test,Value,Value,Level\n2025-01-01,Potassium,4.4,4.5,4.6\n'}, {}),
    ('parse', "Layouts.two_columns_for_one_part_are_said-6", {'n.csv': 'Date,Test,Value,Result,Note\n2025-01-01,Potassium,4.4,,fasting\n'}, {}),
    ('parse', "Layouts.two_columns_for_one_part_are_said-7", {'n.csv': 'Date,Test,Result,Value\n2025-01-01,Potassium,Normal,4.4\n'}, {'mapping': {'value': 'Value'}}),
    ('parse', "Layouts.two_columns_for_one_part_are_said-8", {'w.csv': [('Date,Test,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value,Value\n2025-01-01,Potassium', 1), (',4.4', 400), ('\n', 1)]}, {}),
    ('parse', "Errors.missing_column_named-1", {'odd_headers.csv': Fixture('csv/odd_headers.csv')}, {}),
    ('parse', "Errors.missing_column_named-2", {'x.csv': 'Date,Test,Units\n2025-01-01,A,mg\n'}, {}),
    ('parse', "Errors.no_readable_rows-1", {'e.csv': 'Date,Test,Value\n2025-01-01,A,\n'}, {}),
    ('parse', "Errors.nothing_to_read-1", {'notes.pdf': '%PDF'}, {}),
    ('parse', "Errors.nothing_to_read-2", {'e.csv': ''}, {}),
    ('parse', "Mapping.by_header-1", {'odd_headers.csv': Fixture('csv/odd_headers.csv')}, {'mapping': {'date': 'When', 'test': 'What', 'value': 'How much', 'unit': 'Measured in'}}),
    ('parse', "Mapping.by_index-1", {'odd_headers.csv': Fixture('csv/odd_headers.csv')}, {'mapping': {'date': 0, 'test': 1, 'value': 2}}),
    ('parse', "Mapping.unknown_column-1", {'odd_headers.csv': Fixture('csv/odd_headers.csv')}, {'mapping': {'date': 'Wann', 'test': 'What', 'value': 'How much'}}),
    ('detect', "Contract.template_imports-1", {'template.csv': 'Date,Test,Value,Unit,Reference range,Flag,Panel\r\n2025-03-14,Hemoglobin,14.2,g/dL,13.5 - 17.5,,CBC\r\n2025-03-14,LDL Cholesterol,131,mg/dL,<100,H,Lipid panel\r\n'}, {}),
    ('parse', "Contract.template_imports-1", {'template.csv': 'Date,Test,Value,Unit,Reference range,Flag,Panel\r\n2025-03-14,Hemoglobin,14.2,g/dL,13.5 - 17.5,,CBC\r\n2025-03-14,LDL Cholesterol,131,mg/dL,<100,H,Lipid panel\r\n'}, {}),
    ('sniff', "SniffUnit.sniff_headers_samples_guesses_and_bounds-1", {'labs.csv': 'Drawn on,Lab test,Number,Unit,Collection Dte\n2025-03-01,Test 1,1.5,g/dL\n2025-03-02,Test 2,2.5,g/dL\n2025-03-03,Test 3,3.5,g/dL\n2025-03-04,Test 4,4.5,g/dL\n2025-03-05,Test 5,5.5,g/dL\n2025-03-06,Test 6,6.5,g/dL\n2025-03-07,Test 7,7.5,g/dL\n2025-03-08,Test 8,8.5,g/dL\n'}, {}),
    ('sniff', "SniffUnit.sniff_lookup_headers_keep_up_to_max_header-1", {'a.csv': 'Very long column name Very long column name Very long column name Very long column name alpha,Lab test,Number\n2025-03-14,Hemoglobin,14.2\n'}, {}),
    ('sniff', "SniffUnit.sniff_lookup_headers_keep_up_to_max_header-2", {'b.csv': 'Very long column name Very long column name Very long column name Very long column name beta,Lab test,Number\n2025-03-14,Hemoglobin,14.2\n'}, {}),
    ('sniff', "SniffUnit.sniff_returns_none_for_non_lab_candidates-1", {'one.csv': 'Notes\nHello\n'}, {}),
    ('sniff', "SniffUnit.sniff_returns_none_for_non_lab_candidates-2", {'two.csv': 'When,What\n2025-03-14,14.2\n'}, {}),
    ('sniff', "SniffUnit.sniff_returns_none_for_non_lab_candidates-3", {'empty.csv': 'Drawn on,Lab test,Number,Unit\n'}, {}),
    ('sniff', "SniffUnit.sniff_returns_none_for_non_lab_candidates-4", {'ctrl.csv': 'Drawn on,Lab test,Number,Unit\n\u202e,\x07,   ,\t\n'}, {}),
    ('sniff', "SniffUnit.sniff_returns_none_for_non_lab_candidates-5", {'a.csv': 'Drawn on,Lab test,Number,Unit\n2025-03-14,Hemoglobin (fictional),14.2,g/dL\n2025-03-15,Glucose (fictional),92,mg/dL\n', 'b.pdf': '%PDF-1.4 fake'}, {}),
    ('sniff', "SniffUnit.sniff_strips_controls_and_truncates-1", {'weird.csv': "HHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHHH\u202e\x07,Lab test,Number\n=cmd|' /C calc'!A0 xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\u2066\x1b,Hemoglobin,14.2\n"}, {}),
    ('sniff', "RowsAddUp.a_quote_mark_left_open_is_said-1", {'l.csv': 'Datum,Analyse,Ergebnis,Notiz\n2025-03-14,Kalium,4.1,"offen\n2025-03-15,Kalium,4.2,\n2025-03-16,Kalium,4.3,'}, {}),
    ('parse', "RowsAddUp.a_quote_mark_left_open_is_said-1", {'l.csv': 'Datum,Analyse,Ergebnis,Notiz\n2025-03-14,Kalium,4.1,"offen\n2025-03-15,Kalium,4.2,\n2025-03-16,Kalium,4.3,'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 0, 'headers': ['Datum', 'Analyse', 'Ergebnis', 'Notiz']}}}),
    ('sniff', "RowsAddUp.a_quote_mark_left_open_is_said-2", {'l.csv': 'Datum,Analyse,Ergebnis,Notiz\n2025-03-14,Kalium,4.1,"offen\n2025-03-15,Kalium,4.2,\n2025-03-16,Kalium,4.3,\n2025-03-17,Kalium,4.4,zu"\n2025-03-18,Kalium,4.5,'}, {}),
    ('parse', "RowsAddUp.a_quote_mark_left_open_is_said-2", {'l.csv': 'Datum,Analyse,Ergebnis,Notiz\n2025-03-14,Kalium,4.1,"offen\n2025-03-15,Kalium,4.2,\n2025-03-16,Kalium,4.3,\n2025-03-17,Kalium,4.4,zu"\n2025-03-18,Kalium,4.5,'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 0, 'headers': ['Datum', 'Analyse', 'Ergebnis', 'Notiz']}}}),
    ('sniff', "RowsAddUp.a_result_is_never_the_header_row-1", {'l.csv': 'Datum;Analyse;Ergebnis;Bewertung\n14.03.2025;Kalium;4,1;\n14.03.2025;Ferritin;12;low\n15.03.2025;Kalium;5,9;high\n16.03.2025;Kalium;4,4;\n'}, {}),
    ('parse', "RowsAddUp.a_result_is_never_the_header_row-1", {'l.csv': 'Datum;Analyse;Ergebnis;Bewertung\n14.03.2025;Kalium;4,1;\n14.03.2025;Ferritin;12;low\n15.03.2025;Kalium;5,9;high\n16.03.2025;Kalium;4,4;\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 0, 'headers': ['Datum', 'Analyse', 'Ergebnis', 'Bewertung']}}}),
    ('sniff', "RowsAddUp.a_result_is_never_the_header_row-2", {'l.csv': 'Datum,Analyse,Ergebnis,Urteil\n2025-03-14,Kalium,4.1,ok\n2025-03-15,Kalium,4.4,Normal\n2025-03-16,Kalium,4.2,Normal\n'}, {}),
    ('parse', "RowsAddUp.a_result_is_never_the_header_row-2", {'l.csv': 'Datum,Analyse,Ergebnis,Urteil\n2025-03-14,Kalium,4.1,ok\n2025-03-15,Kalium,4.4,Normal\n2025-03-16,Kalium,4.2,Normal\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 0, 'headers': ['Datum', 'Analyse', 'Ergebnis', 'Urteil']}}}),
    ('sniff', "RowsAddUp.a_result_is_never_the_header_row-3", {'l.csv': 'Drawn on,Investigation,Outcome,Unit,Notes\n2025-03-14,Kalium,4.1,mmol/L,\n2025-03-15,Kalium,5.9,High,Abnormal\n2025-03-16,Kalium,4.4,mmol/L,\n'}, {}),
    ('parse', "RowsAddUp.a_result_is_never_the_header_row-3", {'l.csv': 'Drawn on,Investigation,Outcome,Unit,Notes\n2025-03-14,Kalium,4.1,mmol/L,\n2025-03-15,Kalium,5.9,High,Abnormal\n2025-03-16,Kalium,4.4,mmol/L,\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 0, 'headers': ['Drawn on', 'Investigation', 'Outcome', 'Unit', 'Notes']}}}),
    ('sniff', "RowsAddUp.a_result_is_never_the_header_row-4", {'l.csv': 'Datum,Analyse,Ergebnis,Low,Hinweis\n2025-03-14,Kalium,negativ,,low\n2025-03-15,Kalium,4.4,3.5,normal\n'}, {}),
    ('parse', "RowsAddUp.a_result_is_never_the_header_row-4", {'l.csv': 'Datum,Analyse,Ergebnis,Low,Hinweis\n2025-03-14,Kalium,negativ,,low\n2025-03-15,Kalium,4.4,3.5,normal\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 0, 'headers': ['Datum', 'Analyse', 'Ergebnis', 'Low', 'Hinweis']}}}),
    ('sniff', "RowsAddUp.a_result_is_never_the_header_row-5", {'l.csv': 'Datum;Analyse;Ergebnis;Urteil\n2025-03-14;Kalium;4,1;\n;Ferritin;negativ;low\n2025-03-15;Kalium;4,2;\n'}, {}),
    ('parse', "RowsAddUp.a_result_is_never_the_header_row-5", {'l.csv': 'Datum;Analyse;Ergebnis;Urteil\n2025-03-14;Kalium;4,1;\n;Ferritin;negativ;low\n2025-03-15;Kalium;4,2;\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 0, 'headers': ['Datum', 'Analyse', 'Ergebnis', 'Urteil']}}}),
    ('sniff', "RowsAddUp.a_result_is_never_the_header_row-6", {'l.csv': ';Analyse;Ergebnis;\n2025-03-14;Kalium;4,1;\n;Ferritin;negativ;low\n'}, {}),
    ('parse', "RowsAddUp.a_result_is_never_the_header_row-6", {'l.csv': ';Analyse;Ergebnis;\n2025-03-14;Kalium;4,1;\n;Ferritin;negativ;low\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 0, 'headers': ['', 'Analyse', 'Ergebnis', '']}}}),
    ('parse', "RowsAddUp.a_second_table_in_another_order_isnt_read-1", {'l.csv': 'Date,Test,Value,Unit\n2025-03-01,Kalium,4.1,mmol/L\n2025-03-02,Kalium,4.2,mmol/L\n2025-03-03,Kalium,4.3,mmol/L\n2025-03-04,Kalium,4.4,mmol/L\n2025-03-05,Kalium,4.5,mmol/L\n2025-03-06,Kalium,4.6,mmol/L\n2025-03-07,Kalium,4.7,mmol/L\n2025-03-08,Kalium,4.8,mmol/L\n2025-03-09,Kalium,4.9,mmol/L\n2025-03-10,Kalium,4.10,mmol/L\n\nDate,Test,Unit,Value\n2025-03-16,Natrium,mmol/L,140\n\nDate,Test,Value,Unit\n'}, {}),
    ('parse', "RowsAddUp.a_second_table_in_another_order_isnt_read-2", {'l.csv': 'Date,Test,Value,Unit\n2025-03-01,Kalium,4.1,mmol/L\n2025-03-02,Kalium,4.2,mmol/L\n2025-03-03,Kalium,4.3,mmol/L\n2025-03-04,Kalium,4.4,mmol/L\n2025-03-05,Kalium,4.5,mmol/L\n2025-03-06,Kalium,4.6,mmol/L\n2025-03-07,Kalium,4.7,mmol/L\n2025-03-08,Kalium,4.8,mmol/L\n2025-03-09,Kalium,4.9,mmol/L\n2025-03-10,Kalium,4.10,mmol/L\n\nTest,Date,Value,Unit\nNatrium,2025-03-16,140,mmol/L\n\nDate,Test,Value,Unit\n'}, {}),
    ('sniff', "RowsAddUp.a_second_table_in_another_order_isnt_read-1", {'l.csv': 'Datum,Analyse,Ergebnis,Einheit\n2025-03-01,Kalium,4.1,mmol/L\n2025-03-02,Kalium,4.2,mmol/L\n2025-03-03,Kalium,4.3,mmol/L\n2025-03-04,Kalium,4.4,mmol/L\n2025-03-05,Kalium,4.5,mmol/L\n2025-03-06,Kalium,4.6,mmol/L\n2025-03-07,Kalium,4.7,mmol/L\n2025-03-08,Kalium,4.8,mmol/L\n2025-03-09,Kalium,4.9,mmol/L\n2025-03-10,Kalium,4.10,mmol/L\n\nAnalyse,Datum,Ergebnis,Einheit\nNatrium,2025-03-16,140,mmol/L\n\nDatum,Analyse,Ergebnis,Einheit\n'}, {}),
    ('parse', "RowsAddUp.a_second_table_in_another_order_isnt_read-3", {'l.csv': 'Datum,Analyse,Ergebnis,Einheit\n2025-03-01,Kalium,4.1,mmol/L\n2025-03-02,Kalium,4.2,mmol/L\n2025-03-03,Kalium,4.3,mmol/L\n2025-03-04,Kalium,4.4,mmol/L\n2025-03-05,Kalium,4.5,mmol/L\n2025-03-06,Kalium,4.6,mmol/L\n2025-03-07,Kalium,4.7,mmol/L\n2025-03-08,Kalium,4.8,mmol/L\n2025-03-09,Kalium,4.9,mmol/L\n2025-03-10,Kalium,4.10,mmol/L\n\nAnalyse,Datum,Ergebnis,Einheit\nNatrium,2025-03-16,140,mmol/L\n\nDatum,Analyse,Ergebnis,Einheit\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2, 'unit': 3}}, 'header_rows': {'l.csv': {'line': 0, 'headers': ['Datum', 'Analyse', 'Ergebnis', 'Einheit']}}}),
    ('sniff', "RowsAddUp.a_second_table_in_another_order_isnt_read-2", {'l.csv': 'Datum,Analyse,Ergebnis,Einheit\n2025-03-01,Kalium,4.1,mmol/L\n2025-03-02,Kalium,4.2,mmol/L\n2025-03-03,Kalium,4.3,mmol/L\n2025-03-04,Kalium,4.4,mmol/L\n2025-03-05,Kalium,4.5,mmol/L\n2025-03-06,Kalium,4.6,mmol/L\n2025-03-07,Kalium,4.7,mmol/L\n2025-03-08,Kalium,4.8,mmol/L\n2025-03-09,Kalium,4.9,mmol/L\n2025-03-10,Kalium,4.10,mmol/L\n\nDatum,Analyse,Einheit,Ergebnis\n2025-03-16,Natrium,mmol/L,140\n\nDatum,Analyse,Ergebnis,Einheit\n'}, {}),
    ('parse', "RowsAddUp.a_second_table_in_another_order_isnt_read-4", {'l.csv': 'Datum,Analyse,Ergebnis,Einheit\n2025-03-01,Kalium,4.1,mmol/L\n2025-03-02,Kalium,4.2,mmol/L\n2025-03-03,Kalium,4.3,mmol/L\n2025-03-04,Kalium,4.4,mmol/L\n2025-03-05,Kalium,4.5,mmol/L\n2025-03-06,Kalium,4.6,mmol/L\n2025-03-07,Kalium,4.7,mmol/L\n2025-03-08,Kalium,4.8,mmol/L\n2025-03-09,Kalium,4.9,mmol/L\n2025-03-10,Kalium,4.10,mmol/L\n\nDatum,Analyse,Einheit,Ergebnis\n2025-03-16,Natrium,mmol/L,140\n\nDatum,Analyse,Ergebnis,Einheit\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2, 'unit': 3}}, 'header_rows': {'l.csv': {'line': 0, 'headers': ['Datum', 'Analyse', 'Ergebnis', 'Einheit']}}}),
    ('sniff', "RowsAddUp.a_second_table_in_another_order_isnt_read-3", {'l.csv': 'Datum,Analyse,Ergebnis,Einheit\n2025-03-01,Kalium,4.1,mmol/L\n2025-03-02,Kalium,4.2,mmol/L\n2025-03-03,Kalium,4.3,mmol/L\n2025-03-04,Kalium,4.4,mmol/L\n2025-03-05,Kalium,4.5,mmol/L\n2025-03-06,Kalium,4.6,mmol/L\n2025-03-07,Kalium,4.7,mmol/L\n2025-03-08,Kalium,4.8,mmol/L\n2025-03-09,Kalium,4.9,mmol/L\n2025-03-10,Kalium,4.10,mmol/L\n\nTest,Date,Unit,Value\nNatrium,2025-03-16,mmol/L,140\n\nDatum,Analyse,Ergebnis,Einheit\n'}, {}),
    ('parse', "RowsAddUp.a_second_table_in_another_order_isnt_read-5", {'l.csv': 'Datum,Analyse,Ergebnis,Einheit\n2025-03-01,Kalium,4.1,mmol/L\n2025-03-02,Kalium,4.2,mmol/L\n2025-03-03,Kalium,4.3,mmol/L\n2025-03-04,Kalium,4.4,mmol/L\n2025-03-05,Kalium,4.5,mmol/L\n2025-03-06,Kalium,4.6,mmol/L\n2025-03-07,Kalium,4.7,mmol/L\n2025-03-08,Kalium,4.8,mmol/L\n2025-03-09,Kalium,4.9,mmol/L\n2025-03-10,Kalium,4.10,mmol/L\n\nTest,Date,Unit,Value\nNatrium,2025-03-16,mmol/L,140\n\nDatum,Analyse,Ergebnis,Einheit\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2, 'unit': 3}}, 'header_rows': {'l.csv': {'line': 0, 'headers': ['Datum', 'Analyse', 'Ergebnis', 'Einheit']}}}),
    ('parse', "RowsAddUp.a_second_table_in_another_order_isnt_read-6", {'l.csv': 'Date,Test,Value,Unit\n2025-03-14,Kalium,4.1,mmol/L\n2025-03-15,Kalium,4.2,mmol/L\nDate,Test,Value,Unit\n2025-03-16,Natrium,140,mmol/L\n'}, {}),
    ('parse', "RowsAddUp.a_second_table_in_another_order_isnt_read-7", {'l.csv': 'Date,Test,Value,Unit\n2025-03-14,Kalium,4.1,mmol/L\n2025-03-15,Kalium,4.2,mmol/L\nDATE,Test,Result,Units\n2025-03-16,Natrium,140,mmol/L\n'}, {}),
    ('parse', "RowsAddUp.a_second_table_in_another_order_isnt_read-8", {'l.csv': 'Date,Test,Value,Unit\n2025-03-14,Kalium,4.1,mmol/L\n2025-03-15,Kalium,4.2,mmol/L\nDate,Test,Value\n2025-03-16,Natrium,140,mmol/L\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-1", {'l.csv': 'Date,Test,Value\n2025-03-14,Kalium,4,1\n2025-03-20,Natrium,140\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-2", {'l.csv': 'Date,Test,Value\n2025-03-14,Quick,13,5 H\n2025-03-20,Natrium,140\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-3", {'l.csv': 'Date,Test,Value\n2025-03-14,CRP,<0,5\n2025-03-20,Natrium,140\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-4", {'l.csv': 'Date,Test,Value\n2025-03-14,Kalium,4,1 mmol/L\n2025-03-20,Natrium,140\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-5", {'l.csv': 'Date,Test,Value\n2025-03-14,Thrombozyten,1,250\n2025-03-20,Natrium,140\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-6", {'l.csv': 'Date,Test,Value\n2025-03-14,TSH,0,0125\n2025-03-20,Natrium,140\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-7", {'l.csv': 'Date,Test,Value\n2025-03-14,Kalium,4,1,\n2025-03-20,Natrium,140\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-8", {'l.csv': 'Date,Test,Value,Unit\n2025-03-14,Kalium,4,1,mmol/L\n2025-03-20,Natrium,140,mmol/L\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-9", {'l.csv': 'Date,Test,Value,Unit\n2025-03-14,Kalium,4,1,\n2025-03-20,Natrium,140,mmol/L\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-10", {'l.csv': 'Date,Test,Value,Unit\n2025-03-14,Kalium,4,1 mmol/L\n2025-03-20,Natrium,140,mmol/L\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-11", {'l.csv': 'Date,Test,Value,Unit\n2025-03-14,INR,2,5\n2025-03-20,Natrium,140,mmol/L\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-12", {'l.csv': 'Date,Test,Value,Unit,Flag\n2025-03-14,Kalium,4,1,mmol/L,\n2025-03-20,Natrium,140,mmol/L,\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-13", {'l.csv': 'Date,Test,Value,Unit,Flag\n2025-03-14,Kalium,4,1,mmol/L\n2025-03-20,Natrium,140,mmol/L,\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-14", {'l.csv': 'Date,Test,Value,Unit,Reference range\n2025-03-14,Kalium,4,1,mmol/L,3,5-5,1\n2025-03-20,Natrium,140,mmol/L,135-145\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-15", {'l.csv': 'Date,Test,Value,Range\n2025-03-14,Kalium,4,1,3-5\n2025-03-20,Natrium,140,135-145\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-16", {'l.csv': 'Date,Test,Value,Einheit,Notiz\n2025-03-14,Kalium,4,1,mmol/L\n2025-03-20,Natrium,140,mmol/L,\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-17", {'l.csv': 'Date,Test,Value,Low,High\n2025-03-14,Kalium,4,1,3,5,5,1\n2025-03-20,Natrium,140,135,145\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-18", {'l.csv': 'Date,Test,Value,Low,High\n2025-03-14,Kalium,4,1,3,5\n2025-03-20,Natrium,140,135,145\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-19", {'l.csv': 'Date,Test,Value,Note\n2025-03-14,Kalium,4,1,fasting\n2025-03-20,Natrium,140,fasting\n'}, {}),
    ('sniff', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-1", {'l.csv': 'Datum,Analyse,Ergebnis\n2025-03-14,Kalium,4,1\n2025-03-15,Kalium,5\n'}, {}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-20", {'l.csv': 'Datum,Analyse,Ergebnis\n2025-03-14,Kalium,4,1\n2025-03-15,Kalium,5\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 0, 'headers': ['Datum', 'Analyse', 'Ergebnis']}}}),
    ('parse', "RowsAddUp.a_value_split_by_its_comma_isnt_saved_as_half-21", {'l.csv': 'Date,Test,Value\n2025-03-14,Thrombozyten,1,250\n2025-03-15,Kalium,4.1\n'}, {}),
    ('parse', "RowsAddUp.known_column_names_too-1", {'l.csv': 'My labs\nDatum,Analyse,Ergebnis\n2025-03-13,Kalium,4.0\nDate,Test,Value\n2025-03-14,Kalium,4.1\nDATE,Test,Value\n'}, {}),
    ('sniff', "RowsAddUp.line_breaks_in_quotes-1", {'l.csv': '"Datum\nder Probe",Analyse,Ergebnis,Notiz\n2025-03-14,Kalium,4.1,"n\xfcchtern,\nmorgens"\n2025-03-15,Kalium,4.2,\n'}, {}),
    ('parse', "RowsAddUp.line_breaks_in_quotes-1", {'l.csv': '"Datum\nder Probe",Analyse,Ergebnis,Notiz\n2025-03-14,Kalium,4.1,"n\xfcchtern,\nmorgens"\n2025-03-15,Kalium,4.2,\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 0, 'headers': ['Datum der Probe', 'Analyse', 'Ergebnis', 'Notiz']}}}),
    ('parse', "RowsAddUp.read_with_the_row_matched_or_not_at_all-1", {'l.csv': 'Datum,Analyse,Ergebnis\n2025-03-14,Kalium,4.1\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 1, 'headers': ['Datum', 'Analyse', 'Ergebnis']}}}),
    ('parse', "RowsAddUp.read_with_the_row_matched_or_not_at_all-2", {'l.csv': 'Datum,Analyse,Ergebnis\n2025-03-14,Kalium,4.1\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 0, 'headers': ['Datum', 'Analyse', 'Wert']}}}),
    ('parse', "RowsAddUp.read_with_the_row_matched_or_not_at_all-3", {'l.csv': 'Datum,Analyse,Ergebnis\n2025-03-14,Kalium,4.1\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 99, 'headers': ['Datum', 'Analyse', 'Ergebnis']}}}),
    ('sniff', "RowsAddUp.results_without_column_names_arent_matched-1", {'l.csv': '2025-03-14;Ferritin;12;low\n;Ferritin;negativ;low\n2025-03-15;Kalium;4,1;\n'}, {}),
    ('refusal', "RowsAddUp.results_without_column_names_arent_matched-1", {'l.csv': '2025-03-14;Ferritin;12;low\n;Ferritin;negativ;low\n2025-03-15;Kalium;4,1;\n'}, {}),
    ('sniff', "RowsAddUp.the_header_again_a_footer_and_rows_without_a_date_or_value-1", {'l.csv': 'Datum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\nDatum;Analyse;Ergebnis\n15.03.2025;Kalium;4,2\n;Kalium;4,3\n16.03.2025;Kalium;\nEnde des Berichts\n'}, {}),
    ('parse', "RowsAddUp.the_header_again_a_footer_and_rows_without_a_date_or_value-1", {'l.csv': 'Datum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\nDatum;Analyse;Ergebnis\n15.03.2025;Kalium;4,2\n;Kalium;4,3\n16.03.2025;Kalium;\nEnde des Berichts\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 0, 'headers': ['Datum', 'Analyse', 'Ergebnis']}}}),
    ('sniff', "RowsAddUp.titles_blank_lines_and_sep-1", {'l.csv': 'Lab export for Robin (fictional)\nDatum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\n15.03.2025;Kalium;4,2\n'}, {}),
    ('parse', "RowsAddUp.titles_blank_lines_and_sep-1", {'l.csv': 'Lab export for Robin (fictional)\nDatum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\n15.03.2025;Kalium;4,2\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 1, 'headers': ['Datum', 'Analyse', 'Ergebnis']}}}),
    ('sniff', "RowsAddUp.titles_blank_lines_and_sep-2", {'l.csv': 'Lab export for Robin (fictional);;\n\n;;\nDatum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\n15.03.2025;Kalium;4,2\n'}, {}),
    ('parse', "RowsAddUp.titles_blank_lines_and_sep-2", {'l.csv': 'Lab export for Robin (fictional);;\n\n;;\nDatum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\n15.03.2025;Kalium;4,2\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 3, 'headers': ['Datum', 'Analyse', 'Ergebnis']}}}),
    ('sniff', "RowsAddUp.titles_blank_lines_and_sep-3", {'l.csv': 'Robin Example (fictional), 12 Main St, Springfield\nDatum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\n15.03.2025;Kalium;4,2\n'}, {}),
    ('parse', "RowsAddUp.titles_blank_lines_and_sep-3", {'l.csv': 'Robin Example (fictional), 12 Main St, Springfield\nDatum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\n15.03.2025;Kalium;4,2\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 1, 'headers': ['Datum', 'Analyse', 'Ergebnis']}}}),
    ('sniff', "RowsAddUp.titles_blank_lines_and_sep-4", {'l.csv': 'Patient;Robin (fictional);DOB;01.01.1990\n\nPrinted;16.03.2025\nDatum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\n15.03.2025;Kalium;4,2\n'}, {}),
    ('parse', "RowsAddUp.titles_blank_lines_and_sep-4", {'l.csv': 'Patient;Robin (fictional);DOB;01.01.1990\n\nPrinted;16.03.2025\nDatum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\n15.03.2025;Kalium;4,2\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 3, 'headers': ['Datum', 'Analyse', 'Ergebnis']}}}),
    ('sniff', "RowsAddUp.titles_blank_lines_and_sep-5", {'l.csv': 'sep=;\nDatum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\n15.03.2025;Kalium;4,2\n'}, {}),
    ('parse', "RowsAddUp.titles_blank_lines_and_sep-5", {'l.csv': 'sep=;\nDatum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\n15.03.2025;Kalium;4,2\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 1, 'headers': ['Datum', 'Analyse', 'Ergebnis']}}}),
    ('sniff', "RowsAddUp.titles_blank_lines_and_sep-6", {'l.csv': '"sep=;"\n\nDatum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\n15.03.2025;Kalium;4,2\n'}, {}),
    ('parse', "RowsAddUp.titles_blank_lines_and_sep-6", {'l.csv': '"sep=;"\n\nDatum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\n15.03.2025;Kalium;4,2\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 2, 'headers': ['Datum', 'Analyse', 'Ergebnis']}}}),
    ('sniff', "RowsAddUp.titles_blank_lines_and_sep-7", {'l.csv': '\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\nDatum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\n15.03.2025;Kalium;4,2\n'}, {}),
    ('parse', "RowsAddUp.titles_blank_lines_and_sep-7", {'l.csv': '\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\nDatum;Analyse;Ergebnis\n14.03.2025;Kalium;4,1\n15.03.2025;Kalium;4,2\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 30, 'headers': ['Datum', 'Analyse', 'Ergebnis']}}}),
    ('sniff', "RowsAddUp.titles_blank_lines_and_sep-8", {'l.csv': 'sep=|\nDatum|Analyse, Probe|Ergebnis\n2025-03-14|Kalium, Serum|4,1\n'}, {}),
    ('parse', "RowsAddUp.titles_blank_lines_and_sep-8", {'l.csv': 'sep=|\nDatum|Analyse, Probe|Ergebnis\n2025-03-14|Kalium, Serum|4,1\n'}, {'mapping': {'l.csv': {'date': 0, 'test': 1, 'value': 2}}, 'header_rows': {'l.csv': {'line': 1, 'headers': ['Datum', 'Analyse, Probe', 'Ergebnis']}}}),
    ('parse', "RowsAddUp.where_it_cant_be_told_the_row_is_kept_and_said-1", {'l.csv': 'Date,Test,Value\n2025-03-14,Natrium,140,12\n2025-03-15,Kalium,5,fasting\n'}, {}),
    ('parse', "RowsAddUp.where_it_cant_be_told_the_row_is_kept_and_said-2", {'l.csv': 'Date,Test,Value,Sample\n2025-03-14,Natrium,140,12,fasting\n2025-03-15,Kalium,5,13\n'}, {}),
    ('parse', "RowsAddUp.where_it_cant_be_told_the_row_is_kept_and_said-3", {'l.csv': 'Date,Test,Value,Flag\n2025-03-14,Kalium,4,1,\n2025-03-15,Kalium,5,2,\n'}, {}),
    ('parse', "RowsAddUp.where_it_cant_be_told_the_row_is_kept_and_said-4", {'l.csv': 'Date,Test,Value,Low,Unit,Note\n2025-03-14,Kalium,4,1,3,mmol/L\n2025-03-15,Kalium,5,3,mmol/L\n'}, {}),
    ('parse', "RowsAddUp.where_it_cant_be_told_the_row_is_kept_and_said-5", {'l.csv': 'Date,Test,Value,Unit\n2025-03-14,INR,2,1\n2025-03-15,Kalium,5,mmol/L\n'}, {}),
    ('parse', "RowsAddUp.where_it_cant_be_told_the_row_is_kept_and_said-6", {'l.csv': 'Date,Test,Value,Low,High\n2025-03-14,Kalium,4,3,5,\n2025-03-15,Kalium,5,3,5\n'}, {}),
    ('parse', "RowsAddUp.whole_numbers_are_kept_whatever_follows_them-1", {'l.csv': 'Date,Test,Value,Unit\n2025-03-01,Probe,4,mmol/L\n2025-03-02,Probe,140,\n2025-03-03,Probe,12,%\n2025-03-04,Probe,250,10^3/uL\n2025-03-05,Probe,60,1/min\n2025-03-06,Probe,12,10/uL\n'}, {}),
    ('parse', "RowsAddUp.whole_numbers_are_kept_whatever_follows_them-2", {'l.csv': 'Date,Test,Value,Note\n2025-03-01,Probe,140,12\n2025-03-02,Probe,5,1\n2025-03-03,Probe,7,\n'}, {}),
    ('parse', "RowsAddUp.whole_numbers_are_kept_whatever_follows_them-3", {'l.csv': 'Date,Test,Value,\n2025-03-01,Probe,140,12\n2025-03-02,Probe,5,1\n'}, {}),
    ('parse', "RowsAddUp.whole_numbers_are_kept_whatever_follows_them-4", {'l.csv': 'Date,Test,Value\n2025-03-01,Probe,4,fasting\n2025-03-02,Probe,5,2 h after a meal\n2025-03-03,Probe,6\n'}, {}),
    ('parse', "RowsAddUp.whole_numbers_are_kept_whatever_follows_them-5", {'l.csv': 'Date,Test,Value\n2025-03-01,Probe,4.1,12\n2025-03-02,Probe,140,12\n2025-03-03,Probe,5,1\n'}, {}),
    ('parse', "RowsAddUp.whole_numbers_are_kept_whatever_follows_them-6", {'l.csv': 'Date,Test,Value\n2025-03-01,Probe,"4,1",12\n2025-03-02,Probe,"5,2",\n'}, {}),
    ('parse', "RowsAddUp.whole_numbers_are_kept_whatever_follows_them-7", {'l.csv': 'Date,Test,Value,Low,High\n2025-03-01,Probe,4,3,5\n2025-03-02,Probe,5,3,5,fasting\n2025-03-03,Probe,140,135,145\n'}, {}),
    ('parse', "RowsAddUp.whole_numbers_are_kept_whatever_follows_them-8", {'l.csv': 'Date,Test,Value,Low,High\n2025-03-01,Probe,4,3,5,\n2025-03-02,Probe,140,135,145,\n2025-03-03,Probe,7,,,\n'}, {}),
    ('parse', "RowsAddUp.whole_numbers_are_kept_whatever_follows_them-9", {'l.csv': 'Date,Test,Value,Unit,Flag\n2025-03-01,Probe,2.4,1,\n2025-03-02,Probe,3,1,H\n'}, {}),
    ('parse', "Dates.a_choice_reads_them_that_way_and_the_note_goes-1", {'a.csv': 'Date,Test,Result,Units\n3/11/2026,Ferritin,40,ng/mL\n'}, {'dates': {'a.csv': {'/': 'month first'}}, 'prefer': 'month first'}),
    ('parse', "Dates.a_choice_reads_them_that_way_and_the_note_goes-2", {'a.csv': 'Date,Test,Result,Units\n3/11/2026,Ferritin,40,ng/mL\n'}, {'dates': {'a.csv': {'/': 'day first'}}, 'prefer': 'month first'}),
    ('parse', "Dates.a_choice_reads_them_that_way_and_the_note_goes-3", {'a.csv': 'Date,Test,Result,Units\n3-11-2026,Ferritin,40,ng/mL\n'}, {'dates': {'a.csv': {'-': 'month first'}}, 'prefer': 'month first'}),
    ('parse', "Dates.a_choice_reads_them_that_way_and_the_note_goes-4", {'a.csv': 'Date,Test,Result,Units\n3-11-2026,Ferritin,40,ng/mL\n'}, {'dates': {'a.csv': {'-': 'day first'}}, 'prefer': 'month first'}),
    ('parse', "Dates.a_choice_reads_them_that_way_and_the_note_goes-5", {'a.csv': 'Date,Test,Result,Units\n3.11.2026,Ferritin,40,ng/mL\n'}, {'dates': {'a.csv': {'.': 'month first'}}, 'prefer': 'month first'}),
    ('parse', "Dates.a_choice_reads_them_that_way_and_the_note_goes-6", {'a.csv': 'Date,Test,Result,Units\n3.11.2026,Ferritin,40,ng/mL\n'}, {'dates': {'a.csv': {'.': 'day first'}}, 'prefer': 'month first'}),
    ('parse', "Dates.a_choice_reads_them_that_way_and_the_note_goes-7", {'a.csv': 'Date,Test,Result,Units\n3/11/2026,Ferritin,40,ng/mL\n'}, {'dates': {'a.csv': {'/': 'sideways', '-': 'day first'}, 'b.csv': {'/': 'day first'}}}),
    ('parse', "Dates.a_date_with_a_zero_in_it_is_no_example-1", {'a.csv': 'Date,Test,Result,Units\n0/5/2026,Ferritin,40,ng/mL\n3/11/2026,Ferritin,41,ng/mL\n'}, {}),
    ('parse', "Dates.a_date_with_a_zero_in_it_is_no_example-2", {'a.csv': 'Date,Test,Result,Units\n0/5/2026,Ferritin,40,ng/mL\n2026-03-11,Ferritin,41,ng/mL\n'}, {}),
    ('parse', "Dates.dashes_and_dots_read_day_first_and_the_account_reads_all_but_dots-1", {'a.csv': 'Date,Test,Result,Units\n03-11-2026,Ferritin,40,ng/mL\n'}, {}),
    ('parse', "Dates.dashes_and_dots_read_day_first_and_the_account_reads_all_but_dots-2", {'a.csv': 'Date,Test,Result,Units\n03-11-2026,Ferritin,40,ng/mL\n'}, {'prefer': 'month first'}),
    ('parse', "Dates.dashes_and_dots_read_day_first_and_the_account_reads_all_but_dots-3", {'a.csv': 'Date,Test,Result,Units\n03-11-2026,Ferritin,40,ng/mL\n'}, {'prefer': 'day first'}),
    ('parse', "Dates.dashes_and_dots_read_day_first_and_the_account_reads_all_but_dots-4", {'a.csv': 'Date,Test,Result,Units\n03/11/2026,Ferritin,40,ng/mL\n'}, {'prefer': 'day first'}),
    ('parse', "Dates.dashes_and_dots_read_day_first_and_the_account_reads_all_but_dots-5", {'a.csv': 'Date,Test,Result,Units\n03/11/2026,Ferritin,40,ng/mL\n'}, {'prefer': 'month first'}),
    ('parse', "Dates.dashes_and_dots_read_day_first_and_the_account_reads_all_but_dots-6", {'a.csv': 'Date,Test,Result,Units\n03.11.2026,Ferritin,40,ng/mL\n'}, {}),
    ('parse', "Dates.dashes_and_dots_read_day_first_and_the_account_reads_all_but_dots-7", {'a.csv': 'Date,Test,Result,Units\n03.11.2026,Ferritin,40,ng/mL\n'}, {'prefer': 'month first'}),
    ('parse', "Dates.dashes_and_dots_read_day_first_and_the_account_reads_all_but_dots-8", {'a.csv': 'Date,Test,Result,Units\n03.11.2026,Ferritin,40,ng/mL\n'}, {'prefer': 'day first'}),
    ('parse', "Dates.each_file_of_an_upload_is_asked_and_answered_on_its_own-1", {'a.csv': 'Date,Test,Result,Units\n3/11/2026,Ferritin,40,ng/mL\n', 'b.csv': 'Date,Test,Result,Units\n5/6/2026,Ferritin,40,ng/mL\n'}, {'dates': {'b.csv': {'/': 'day first'}}}),
    ('parse', "Dates.each_unsettled_separator_is_asked_and_answered_on_its_own-1", {'a.csv': 'Date,Test,Result,Units\n3/11/2026,Ferritin,40,ng/mL\n04-05-2026,Ferritin,41,ng/mL\n06.07.2026,Ferritin,42,ng/mL\n7-8-2026,Ferritin,43,ng/mL\n2026-01-02,Ferritin,44,ng/mL\n'}, {}),
    ('parse', "Dates.each_unsettled_separator_is_asked_and_answered_on_its_own-2", {'a.csv': 'Date,Test,Result,Units\n3/11/2026,Ferritin,40,ng/mL\n04-05-2026,Ferritin,41,ng/mL\n06.07.2026,Ferritin,42,ng/mL\n7-8-2026,Ferritin,43,ng/mL\n2026-01-02,Ferritin,44,ng/mL\n'}, {'dates': {'a.csv': {'-': 'month first'}}}),
    ('parse', "Dates.nothing_is_asked_where_the_file_settles_it-1", {'a.csv': 'Date,Test,Result,Units\n3/11/2026,Ferritin,40,ng/mL\n3/14/2026,Ferritin,41,ng/mL\n'}, {'dates': {'a.csv': {'/': 'day first'}}, 'prefer': 'day first'}),
    ('parse', "Dates.nothing_is_asked_where_the_file_settles_it-2", {'a.csv': 'Date,Test,Result,Units\n3/11/2026,Ferritin,40,ng/mL\n14/3/2026,Ferritin,41,ng/mL\n'}, {'dates': {'a.csv': {'/': 'day first'}}, 'prefer': 'day first'}),
    ('parse', "Dates.nothing_is_asked_where_the_file_settles_it-3", {'a.csv': 'Date,Test,Result,Units\n2026-03-11,Ferritin,40,ng/mL\n'}, {'dates': {'a.csv': {'/': 'day first'}}, 'prefer': 'day first'}),
    ('parse', "Dates.nothing_is_asked_where_the_file_settles_it-4", {'a.csv': 'Date,Test,Result,Units\n3/3/2026,Ferritin,40,ng/mL\n'}, {'dates': {'a.csv': {'/': 'day first'}}, 'prefer': 'day first'}),
    ('parse', "Dates.slashes_are_asked_and_read_as_today_with_nobody_to_ask-1", {'a.csv': 'Date,Test,Result,Units\n3/11/2026,Ferritin,40,ng/mL\n04/05/2026,Ferritin,41,ng/mL\n'}, {}),
]

BOM = "\ufeff"
HEAD = "Date,Test,Value,Unit,Reference range,Flag\n"
ROW = "2025-03-14,Hemoglobin,14.2,g/dL,13.5 - 17.5,\n"
DTV = {"date": 0, "test": 1, "value": 2}
MONTH_FIRST, DAY_FIRST = "month first", "day first"


# every header spelling the importer knows, a field each
SPELLINGS = {
    'date': ('date|collected|collection date|collection date time|collected date|date collected|specimen '
             'date|sample date|draw date|date drawn|test date|observation date|result date|date of service|service'
             ' date|date time|datetime|timestamp|effective date|reported|date reported|resulted'),
    'time': ('time|collection time|collected time|time collected|draw time'),
    'test': ('test|test name|tests|analyte|analyte name|component|component name|name|lab test|lab name|lab test '
             'name|parameter|item|observation|observation name|result '
             'name|measure|marker|biomarker|description|test description'),
    'value': ('value|result|result value|results|numeric value|value numeric|measurement|reading|observed '
              'value|observation value|your value|your result|level|amount'),
    'unit': ('unit|units|uom|unit of measure|units of measure|result unit|result units|measurement unit'),
    'range': ('range|reference range|ref range|reference interval|ref interval|normal range|reference|standard '
              'range|reference values|reference value|expected range|normal|normal values|ref|ref ranges|reference '
              'ranges|target range'),
    'low': ('low|ref low|reference low|range low|low range|lower limit|lower bound|min|minimum|normal low|low '
            'limit|low normal|lo|ref range low|reference range low|lower reference limit|lower ref'),
    'high': ('high|ref high|reference high|range high|high range|upper limit|upper bound|max|maximum|normal '
             'high|high limit|high normal|hi|ref range high|reference range high|upper reference limit|upper ref'),
    'flag': ('flag|flags|abnormal flag|abnormal flags|abnormal|abn|h l|hl|interpretation|abnormal indicator|result'
             ' flag|out of range|indicator'),
    'panel': ('panel|panel name|order|order name|ordered test|test group|group|category|battery|profile|test panel'),
    'lab': ('lab|laboratory|performing lab|performing laboratory|lab name '
            'performing|source|provider|facility|performed at|resulting lab'),
    'loinc': ('loinc|loinc code|loinc number|loinc id|loinc num'),
}

# the importer's tests' own lists of what follows a value's number: not understood, so the whole value is text
NOT_UNDERSTOOD = [("1l.9", "g/dL"), ("1O.2", "mmol/L"), ("9 or 90", "mg/dL"), ("0.9 to 1.1", "mg/dL"), ("4 repeat 14", "mmol/L"),
                  ("13.8 see note 2", "g/dL"), ("1O", "g/dL"), ("1l", "L"), ("1l", ""), ("5.2 mmol/L", "mg/dL"), ("1.5 x10^3", "uL"),
                  ("4.5x", "mmol/L"), ("1l.9", ""), ("1O.2 mmol/L", ""), ("1Og/dL", ""), ("1l g/dL", ""), ("1l/min", ""),
                  ("9 or 90", ""), ("9 repeat/14", ""), ("4,5x", ""), ("1.5 x10^3", ""), ("2 fasting", "")]
UNDERSTOOD = [("5.2 mg/dL", ""), ("5.2 mg/dl", "mg/dL"), ("180mg/dL", ""), ("250 10^3/uL", "K/uL"), ("250 x10E3/uL", ""),
              ("250 x10E3/uL", "K/mcL"), ("6 10^9/L", ""), ("90 mL/min/1.73 m2", ""), ("5.4 % of total Hgb", ""), ("12 mg/g creat", ""),
              ("4 /hpf", ""), ("90 fL", ""), ("45 %", ""), ("15 mm/hr", ""), ("30 mg/24 h", ""), ("6 mIU/mL", ""), ("2 L", "g/dL"),
              ("600 mg/dL H", "mg/dL"), ("5%", ""), ("5 no", ""), ("5 yes", ""), ("0.2 E.U./dL", ""), ("0.2 E.U./dL", "EU/dL")]
FLAG_WORDS = ["A", "AA", "Abnormal", "Critical", "N", "Normal", "HI", "LO", "h", "H*", "(H)", "Critical High", "Panic low", "H", "low"]
FLAGGED = [("5.9 A", "mmol/L"), ("4.1 N", ""), ("30 mg/24 h", ""), ("2 l", ""), ("2 L", "L"), ("5 h", ""),
           ("25.3 \u4e07/\u03bcL", ""), ("250 \u5343/\u00b5L", "K/uL"), ("120 \u0433/L", ""), ("250 #/L", ""), ("5 \u00b5L", "g/dL"),
           ("40 HU", ""), ("5 LU", ""), ("40 HU", "g/L"), ("40 HU H", ""), ("40 H", "mg/dL"), ("40 (L)", "mg/dL"), ("40 [H]", "mg/dL"),
           ("40 *L", "mg/dL"), ("40 Critical-High", "mg/dL"), ("40 mg/dL H", "mg/dL"), ("9 or 90 A", "mmol/L"), ("4.1 final", "mmol/L"),
           ("4.1 yes", "mmol/L"), ("4.1 no", "mmol/L"), ("4.1 y", "mmol/L"), ("4.1 true", "mmol/L"), ("4.1 false", "mmol/L"),
           ("1l.9 A", "mmol/L"), ("4.1 A 5.2", "mmol/L"), ("4.1 H mg/dL", ""), ("4.1 l mmol/L", ""), ("4.1 mmol/L l", "")]
SPELLED_TWO_WAYS = [("K/uL", "K/mcL"), ("K/mcL", "10^9/L"), ("mcg/dL", "ug/dL"), ("sec", "seconds"), ("Million/uL", "M/uL"),
                    ("Mill/mcL", "10*6/uL"), ("units/L", "U/L"), ("IU/L", "U/L"), ("mg/g creat", "mg/g"), ("Thousands/uL", "Tsd/\u00b5l"),
                    ("%", "% of total Hgb"), ("Bil/L", "K/uL"), ("mg/24 hours", "mg/24h"), ("ng/mL", "ug/L"),
                    ("mL/min/1.73 m2", "mL/min/1.73m2"), ("mU/L", "uIU/mL"), ("T/L", "10^12/L"), ("thous/uL", "K/uL"), ("Mio./\u00b5l", "M/uL"),
                    ("Mrd/l", "10^9/L"), ("Gpt/l", "10^9/L"), ("Tpt/l", "10^12/L"), ("Trillion/L", "10^12/L"), ("Billion/L", "10^9/L"),
                    ("\u00b5U/ml", "mU/L"), ("uU/mL", "mU/L"), ("mIU/L", "mU/L"), ("E.U./dL", "EU/dL"), ("mg/24 hrs", "mg/24h"),
                    ("2 hours", "2h"), ("mg/mmol Cr", "mg/mmol"), ("mg/g Krea", "mg/g"), ("% A1c", "%"), ("% of HbA1c", "%"), ("% Hb", "%"),
                    ("\u03bcg/L", "\u00b5g/L"), ("unit/L", "U/L")]
NOT_THE_SAME = [("mg/dL", "mg/L"), ("mg/dL", "mmol/L"), ("K/uL", "M/uL"), ("ug/dL", "mg/dL"), ("ng/mL FEU", "ng/mL DDU"),
                ("U/L", "U/mL"), ("mEq/L", "mmol/L"), ("%", "g/dL"), ("T/L", "K/uL"), ("g/L", "10^9/L"), ("ug/mg creat", "mg/mmol creat")]
UNITS = ("g/dL|mg/dL|K/uL|K/mcL|M/mcL|x10^3/mcL|x10E3/uL|x 10(3)/uL|10*3/uL|10*6/uL|x10*3/uL|Thousand/uL|Thousands/uL|Thousand/mcL|"
         "Million/uL|Millions/uL|Mill/uL|cells/mcL|cells/uL|/mcL|/uL|10^3 cells/uL|%|fL|pg|mEq/L|U/L|IU/L|units/L|mcg/dL|ug/dL|ng/mL|pg/mL|"
         "uIU/mL|mIU/L|mL/min/1.73m2|mL/min/1.73 m2|mL/min/1.73m^2|mL/min/1.73|mm/hr|mg/g creat|ug/mg creat|mcg/mg creat|% of total Hgb|"
         "% A1c|ng/mL FEU|ug/mL FEU|/HPF|/100 WBC|WBC/hpf|mg/24 h|mg/24 hours|log10 IU/mL|log10 copies/mL|copies/mL|mOsm/kg|sec|seconds|ratio|"
         "mg/dL calc|S/CO|10^9/L|x 10^9/L|10*9/L|10 9/L|10^12/L|g/L|mmol/L|umol/L|\u00b5mol/L|nmol/L|pmol/L|fmol/L|miu/L|mU/L|kU/L|ml/min/1.73m2|"
         "mg/mmol|mg/mmol Cr|mmol/mol|mmol/mol Hb|ug/L|% HbA1c|% Hb|mm/h|mm/1h|Bil/L|Billion/L|Trillion/L|"
         "Tsd/\u00b5l|Tsd./\u00b5l|Mio/\u00b5l|Mio./\u00b5l|Mrd/l|Gpt/l|Tpt/l|G/l|T/l|Giga/L|Tera/L|mg/dl|\u00b5g/l|ng/ml|\u00b5U/ml|mU/l|\u00b5kat/l|mval/l|"
         "mg/g Krea|l/l|UI/L|mUI/L|\u00b5UI/mL|kIU/L|kUA/L|gm|mg|nmol/min/mL|U/g Hb|lakhs/cumm").split("|")
NOT_UNITS = ("or 90|- 5|to 7|(repeat)|, 4.2|x10^3|x 10(3)|10*6|casts|repeat|nicht auswertbar|see note 2|of 3|fasting|O.2 mmol/L|l g/dL|O/L|"
             "14 mg/dL|/80 mmHg|/10|n/a|H/L|repeat/14|or 90 mg/dL|- 5/hpf|mg/dL 10 mg/dL|mg/dL see note|mg/dL (repeat)|g/dL or 14|"
             "h after a meal/drink").split("|")
# a number and its unit with no space between
TOUCHING = ["6.1K/mcL", "5IU/L", "6,1Tsd/\u00b5l", "12sec", "280mOsm/kg", "1l.9", "1O.2", "1O.2 mmol/L", "1Og/dL", "1Omg/dL", "1lg/dL",
            "1l g/dL", "1l/min", "1Smg/dL", "4.5x", "1O", "1l", "5l/min", "5oz", "5osm/kg", "5log IU/mL", "5bil/L", "5billion/L",
            "5ib/L", "5sec", "5s/co ratio", "5bb/L", "5zz/L", "5lpf", "5s", "5o/L", "5i/L"]
# the words and shapes a unit is made of
UNIT_SHAPES = ("x10^3/uL|x 10*6/uL|10 9/L|10(3)/uL|x103/uL|x1000/uL|10e3/uL|x10^3 cells/uL|x10*12/L|10^123/L|x10/uL|9 14 mg/dL|"
               "mg/14 mg/dL|mL/min/1.73 m2|mg/24 h|/100 WBC|WBC/100 WBC|mg/1.73 m2|mg/2 h|mg/12 h|mg/48 h|mg/72 h|mg/1000 h|1.73|/1.73|"
               "g cr|g crea|g creat|g creatinine|g krea|g kreatinin|g hb|g hgb|g hemoglobin|g haemoglobin|g a1c|g hba1c|ml feu|ml ddu|g prot|"
               "g protein|g bce|cm h2o|mg/dl calc|mg/dl calculated|log copies|log10 copies|arb units|arb u/ml|gpl u/ml|mpl u/ml|cu mm|sq m|"
               "cells ul|% of|% total|% normal|% activity|% sat|% saturation|% ngsp|% dcct|% rbc|% wbc|% nrbc|% cells|% inhibition|% lymphs|"
               "tsd./ul|mm3|/mm3|m^2|kg/m^2|kg/m2|abcdefghijklmn/l|abcdefghijklmno/l|a b c d/l|mg/dl cr hb prot|g/l/|g//l").split("|")
UNIT_ALONE = ("% g gm gms gram grams mg mcg ug ng pg fg kg lb lbs l dl ml ul mcl nl pl fl mol mmol umol nmol pmol fmol meq mosm iu ui miu "
              "mui uiu uui kiu u mu uu ku kua units unit sec secs seconds sek s min minutes h hr hrs hours mm cm in mmhg kpa bpm ph ratio "
              "index titer copies cells hpf lpf cfu feu eu au ru hu lu percent inch inches ai mom gpl mpl apl inr mg% g% gm% vol%").split() + [
              "mm hg", "cu mm", "s/co ratio", "index value", "arb units"]
NO_UNIT_WORDS = "o i or to and see note no not repeat repeated pos neg positive negative trace normal abnormal high low hi lo".split()


def _probes(pairs, reference="3 - 500", head="Date,Test,Value,Unit,Reference range", tests=None):
    """One (value, unit) a row, quoted, each on a day of its own."""
    def cell(text):
        return '"' + text.replace('"', '""') + '"'
    return head + "\n" + "".join(
        ",".join([f"2025-{i // 28 + 1:02d}-{i % 28 + 1:02d}", tests[i] if tests else "Probe", cell(v), cell(u), reference]) + "\n"
        for i, (v, u) in enumerate(pairs))


def _text_after():
    """[(name, files, choices)] of parse: what follows a value's number."""
    two_ways = [p for a, b in SPELLED_TWO_WAYS for p in ((f"5 {a}", b), (f"5 {b}", a))]
    unlike = [p for a, b in NOT_THE_SAME for p in ((f"5 {a}", b), (f"5 {b}", a))]
    flags = [p for w in FLAG_WORDS for p in ((f"4.1 {w}", "mmol/L"), (f"4.1 mmol/L {w}", "mmol/L"), (f"4.1 mmol/L {w}", ""),
                                             (f"4.1 {w} mmol/L", ""))]
    words = [("% of of of of of of of", ""), ("% of of of of of of of of", "")]
    forty = "a" * 14 + "/" + "b" * 14 + "/" + "c" * 10
    lengths = [(f"5 {forty}", ""), (f"5 {forty}c", ""), ("5 mg/dL" + " " * 74 + "H", "mg/dL"),
               ("5 mg/dL" + " " * 75 + "H", "mg/dL")] + [(f"5 {v}", u) for v, u in words] + \
        [("5 " + "q" * n, "q" * n) for n in (60, 61)]
    out = [("not_understood", NOT_UNDERSTOOD), ("understood", UNDERSTOOD), ("flag_words", flags), ("flags_and_units", FLAGGED),
           ("unlike_units", unlike), ("length_limits", lengths),
           ("units_by_shape", [(f"5.2 {u}", "") for u in UNITS]), ("not_units", [(f"9 {u}", "") for u in NOT_UNITS]),
           ("touching", [(v, "") for v in TOUCHING]), ("unit_shapes", [(f"9 {u}", "") for u in UNIT_SHAPES]),
           ("units_alone", [(f"9 {u}", "") for u in UNIT_ALONE]), ("units_alone_touching", [(f"9{u}", "") for u in UNIT_ALONE]),
           ("no_unit_words", [(f"9 {u}{end}", "") for u in NO_UNIT_WORDS for end in ("", "/L")])]
    out = [(f"after.{name}", {"l.csv": _probes(pairs)}, {}) for name, pairs in out]
    out.append(("after.spelled_two_ways", {"l.csv": _probes(two_ways)}, {}))
    out.append(("after.one_unit_for_one_test", {"l.csv": _probes(
        [("4 mEq/L", "mmol/L")] * 3 + [("33 %", "g/dL")], tests=["Potassium", "Sodium", "Probe", "MCHC"])}, {}))
    return out


def _numbers():
    """[(name, files, choices)] of parse: decimal commas, and values a comma splits."""
    def semi(values):
        return {"l.csv": _values(values)}

    def comma(values):
        return {"l.csv": _values(values, head="Date,Test,Value,Unit", delimiter=",")}

    def split(head, rows):
        return {"l.csv": head + "\n" + "".join(r + "\n" for r in rows)}

    out = [
        ("commas.a_bound_shows_them", comma(['"<4,5"', '"1,250"'])),
        ("commas.a_point_outweighs_them", comma(['"4,5"', '"1,250"', "<4.5"])),
        ("commas.a_point_alone", comma(['"1,250"', "4.5"])),
        ("commas.two_groups_alone", semi(["1,250,000", "1,250"])),
        ("commas.two_groups_of_points_alone", semi(["1.250.000", "1,250"])),
        ("commas.groups_that_cant_be", semi(["12,34.5", "1,25,000", "1234,500", "1,250"])),
        ("commas.a_grouping_in_two_and_three", semi(["1,25,000", "2,500"])),
    ]
    for name, mark in (("an_apostrophe", "'"), ("a_no_break_space", "\u00a0"), ("a_narrow_space", "\u202f")):
        out.append((f"commas.grouped_by_{name}", semi([f"1{mark}234,5", "1,250"])))
        out.append((f"commas.grouped_by_{name}_alone", semi([f"1{mark}250", "1,250"])))
    for name, number in (("a_plus", "+4,5"), ("a_minus", "-4,5"), ("an_exponent", "1.2E-3")):
        out.append((f"commas.{name}_as_evidence", semi([number, "1,250"])))
    for name, number in (("a_plus", "+1,250"), ("a_minus", "-1,250")):   # in thousands, or it can be: no evidence
        out.append((f"commas.{name}_before_a_group", semi([number, "1,250"])))
    out += [
        ("split.thousands_with_a_point", split("Date,Test,Value", ["2025-03-14,A,1,234.5"])),
        ("split.a_percent_sign", split("Date,Test,Value", ["2025-03-14,A,4,1 %"])),
        ("split.a_row_short_of_its_range", split("Date,Test,Value,Unit,Range", ["2025-03-14,K,4,1,mmol/L"])),
        ("split.what_moved_back_doesnt_fit", split("Date,Test,Value,Low", ["2025-03-14,A,4,1,abc"])),
        ("split.a_file_of_points", split("Date,Test,Value", ["2025-03-14,A,4.1", "2025-03-15,B,4,1"])),
        ("split.a_file_of_points_and_three_digits", split("Date,Test,Value", ["2025-03-14,A,4.1", "2025-03-15,B,1,250"])),
        ("split.not_in_a_semicolon_file", {"l.csv": "Date;Test;Value\n2025-03-14;Natrium;140;12\n"}),
        ("split.a_date_after_the_value", split("Test,Value,Date", ["A,4,1,2025-03-14"])),
        ("split.no_date_after_the_value", split("Test,Value,Date,Note", ["A,4,12,soon,x", "B,5,2025-03-14,y"])),
        ("split.a_unit_of_no_letters", split("Date,Test,Value,Note,Unit", ["2025-03-14,A,4,1,x,12"])),
        ("split.a_unit_as_other_rows_have_it", split("Date,Test,Value,Unit,Range", ["2025-03-14,K,4,1,mmol",
                                                                                   "2025-03-15,B,5,mmol,"])),
        ("split.digits_of_their_own", split("Date,Test,Value,Nr,Note", ["2025-03-14,K,4,1,", "2025-03-15,B,5,2,"])),
        ("split.a_no_break_space_before_the_number", split("Date,Test,Value,Unit", ["2025-03-14,Kalium,\u00a04,1"])),
        ("split.a_flag_in_brackets_after_it", split("Date,Test,Value,Unit", ["2025-03-14,Kalium,4,1 (H),mmol/L"])),
        ("split.a_letter_after_it", split("Date,Test,Value", ["2025-03-14,Kalium,4,1 g"])),
    ]
    return [(name, files, {}) for name, files in out]


def _shapes():
    """[(name, files, choices)] of parse: the finished shape's rules, dates, times and what a warning quotes."""
    def rows(head, *lines):
        return {"l.csv": head + "\n" + "".join(line + "\n" for line in lines)}

    long = [f"2025-03-14,Probe {i},5,Panel number {i:02d} with a long name of its own" for i in range(8)]
    out = [
        ("shape.only_a_high_column", rows("Date,Test,Value,High", "2025-03-14,A,9,5")),
        ("shape.a_subtitle_past_160", rows("Date,Test,Value,Panel", *long, f"2025-03-15,Probe,5,{'p' * 160}")),
        ("shape.order_without_case", rows("Date,Test,Value,Panel", "2025-03-14,Protein,1,Urinalysis",
                                          "2025-03-14,pH,6,Urinalysis", "2025-03-14,Zorb,1,alpha", "2025-03-14,Quux,1,Beta")),
        ("shape.two_results_at_one_time", rows("Date,Test,Value", "2025-03-14,A,9", "2025-03-14,A,5")),
        ("shape.the_commoner_code_second", rows("Date,Test,Value,LOINC", "2025-03-14,Zorb,1,1111-1",
                                                "2025-03-15,Zorb,2,2222-2", "2025-03-16,Zorb,3,2222-2",
                                                "2025-03-14,d-dimer quantitative,0.3,48065-7",
                                                "2025-03-14,nrbc,1,58413-6")),
        ("shape.the_two_micro_signs", rows("Date,Test,Value,Unit", "2025-03-14,Zorb,1,\u00b5g/L",
                                           "2025-03-15,Zorb,2,\u03bcg/L", "2025-03-16,Zorb,3,mg/L")),
        ("shape.a_panel_of_two_specimens", rows("Date,Test,Value,Panel", "2025-03-14,Glucose,95,CMP + UA",
                                                "2025-03-15,Glucose,95,CMP", "2025-03-16,Glucose,95,Urinalysis",
                                                "2025-03-17,Glucose,95,Urinalysis without microscopic",
                                                '2025-03-17,Hemoglobin,1,"Occult blood, stool"',
                                                '2025-03-17,"amylase, bld (external)",50,Urinalysis',
                                                "2025-03-17,CKD-EPI eGFR,90,Urine")),
        ("range.words", rows("Date,Test,Value,Range", "2025-03-14,A,5,under 5", "2025-03-14,B,5,over 5",
                             "2025-03-14,C,5,more than 5", "2025-03-14,D,9,under 5", "2025-03-14,NRBC,1,0 - 0",
                             "2025-03-14,E,9,1 \u2014 4", "2025-03-14,F,9,1 .. 4",
                             "2025-03-14,G,2,greater than or equal to 60", "2025-03-14,H,5,below 5",
                             "2025-03-14,I,5,above 5", "2025-03-14,J,5,Less than 5", "2025-03-14,K,9,Up to 4",
                             "2025-03-14,L,50,10 TO 40")),
        ("date.more_forms", rows("Date,Test,Value", *(f'"{d}",Probe {i},5' for i, d in enumerate(
            ["03/04-2025", "14/03/2025 08:30.15", "March 2nd 2025", "March 1st, 2025", "March 3rd 2025", "14 Septem 2025",
             "Septem 14 2025", "\u0662\u0660\u0662\u0665-\u0660\u0663-\u0661\u0664", "\uff12\uff10\uff12\uff15-03-14",
             "14/03/2025 08:75", "Mar. 14, 2025", "14 March, 2025", "2025-03-14T12:00:00Z"])))),
        ("date.a_twelve_hour_clock_day_first", {"l.csv": _dates(["14/03/2025 1:05 PM"])}),
        ("date.times_past_their_end", rows("Date,Time,Test,Value", *(f"2025-03-14,{t},Probe {i},5" for i, t in enumerate(
            ["08:75", "08:30:75", "0:30 AM", "13:00 AM", "23:59:59", "14h30", "8.15 a.m."])))),
        ("said.quoted_cells", rows("Date,Test,Value", "o'clock,A,5", "a\\b,A,5", "x\x01y,A,5", "z" * 90 + ",A,5",
                                   "a'b\"c,A,5", "q" * 80 + ",A,5", "r" * 81 + ",A,5")),
        ("said.a_quote_open_in_the_last_value", {"l.csv": 'Date,Test,Value\n2025-03-14,A,"5\n'}),
        ("split.a_quote_open_after_the_comma", {"l.csv": 'Date,Test,Value\n2025-03-14,A,4,"1\n'}),
        ("said.five_lines_above", {"l.csv": "Name,Robin (fictional),DOB\n" * 5 + HEAD + ROW}),
        ("said.five_rows_of_a_kind", rows("Date,Test,Value", "2025-03-14,A,1", *["2025-03-14,,1"] * 5)),
        ("said.twelve_other_columns", rows("Date,Test,Value," + ",".join(f"Extra {i}" for i in range(12)),
                                           "2025-03-14,A,1," + ",".join("x" * 12))),
        ("said.twelve_more_of_one_part", rows("Date,Test,Value" + ",Value" * 12, "2025-03-14,A,1" + ",2" * 12)),
        ("said.canceled", rows("Date,Test,Value,Status", "2025-03-14,A,5,Canceled")),
        ("said.five_rows_marked_cancelled",
         rows("Date,Test,Value,Status", *(f"2025-03-{i + 1:02d},A,5,cancelled" for i in range(5)))),
        ("said.a_quoted_cell_of_80", rows("Date,Test,Value", '"' + "q" * 80 + '",A,5', "2025-03-14,B,1")),
    ]
    out = [(name, files, {}) for name, files in out]
    # names a profile's remembered choices keep as reported
    lab = rows("Date,Test,Value,Unit", "2025-03-14,HGB,14.2,g/dL", "2025-03-15,Zorbium,1,U")
    unit = rows("Date,Test,Value,Unit", "2025-03-14,Sodium,140 mEq/L,mmol/L")
    for name, files, reported in (("hgb_not_remembered", lab, None), ("hgb", lab, ["HGB"]), ("another_case", lab, ["hgb"]),
                                  ("no_known_name", lab, ["Zorbium"]), ("its_units_too", unit, ["Sodium"]),
                                  ("its_units_not_remembered", unit, None)):
        out.append((f"reported.{name}", files, {"reported": reported} if reported else {}))
    coded = rows("Date,Test,Value,Unit,LOINC", "2025-03-14,HGB,14.2,g/dL,718-7", "2025-03-14,Creatinine,1,mg/dL,2161-8")
    out.append(("reported.names_over_codes", coded, {"reported": ["HGB", "Creatinine"]}))
    out.append(("reported.no_code", rows("Date,Test,Value", "2025-03-14,Hemoglobin,14.2"), {"reported": ["Hemoglobin"]}))
    out.append(("mapping.the_name_in_its_own_case", rows("when,When,What,How much,What", "2025-01-01,2025-02-02,A,5,B"),
                {"mapping": {"date": "When", "test": "What", "value": "How much"}}))
    return out


def _spellings():
    """[(call, name, files, choices)]: each header spelling beside the columns a spreadsheet needs, as the mapper is
    offered it, which says what each column was recognised as."""
    out = []
    for field, names in SPELLINGS.items():
        for n, spelling in enumerate(names.split("|")):
            head = [x for f, x in (("date", "Date"), ("test", "Test"), ("value", "Value")) if f != field] + [spelling]
            text = ",".join(head) + "\n" + ",".join(["1"] * len(head)) + "\n"
            out.append(("sniff", f"spelling.{field}.{n:02d}", {"l.csv": text}, {}))
    return out


def _rows(head, rows, delimiter=","):
    """A file of a header row's text and rows of cells."""
    return head + "\n" + "".join(delimiter.join(r) + "\n" for r in rows)


def _values(values, unit="mg/dL", test="Probe", head="Date;Test;Value;Unit", delimiter=";"):
    """One row a value, each on a day of its own."""
    return _rows(head, [(f"2025-{i // 28 + 1:02d}-{i % 28 + 1:02d}", test, v, unit) for i, v in enumerate(values)],
                 delimiter)


def _dates(dates):
    return _rows("Date,Test,Value", [(f'"{d}"', f"Probe {i}", "5") for i, d in enumerate(dates)])


def _reading():
    """[(name, files, choices)]: each is asked of parse, and of detect, reads, sniff and refusal too."""
    one = HEAD + ROW
    out = [
        # which files are read
        ("files.every_extension", {"a.csv": one, "b.tsv": one.replace(",", "\t"), "c.TXT": one, "d.md": one}, {}),
        ("files.no_spreadsheet", {"notes.pdf": "%PDF-1.4"}, {}),
        ("files.empty_upload", {}, {}),
        ("files.an_empty_file", {"e.csv": ""}, {}),
        ("files.only_blank_lines", {"e.csv": "\n\n  \n"}, {}),
        ("files.a_missing_file", {"gone.csv": None}, {}),
        ("files.a_missing_file_beside_one", {"gone.csv": None, "l.csv": one}, {}),
        ("files.larger_than_fifty_megabytes",
         {"big.csv": [("Date,Test,Value\n", 1), ("x" * 1023 + "\n", 51200)]}, {}),
        ("files.one_too_large_beside_one",
         {"big.csv": [("Date,Test,Value\n", 1), ("x" * 1023 + "\n", 51200)], "l.csv": one}, {}),
        ("files.left_beside", {"a.csv": "When,What\n1,2\n", ".hidden.csv": one, "Thumbs.db": "x"}, {}),
        # encodings and line ends
        ("encoding.utf8", {"l.csv": one.replace("Hemoglobin", "H\u00e4moglobin \U0001f7e2")}, {}),
        ("encoding.utf8_one_mark", {"l.csv": BOM + one}, {}),
        ("encoding.utf8_two_marks", {"l.csv": BOM + BOM + one}, {}),
        ("encoding.utf16_little_end", {"l.csv": b"\xff\xfe" + one.encode("utf-16-le")}, {}),
        ("encoding.utf16_big_end", {"l.csv": b"\xfe\xff" + one.encode("utf-16-be")}, {}),
        ("encoding.the_five_undefined_bytes",
         {"l.csv": b"Date,Test,Value,Unit\n2025-03-14,A\x81\x8d\x8f\x90\x9d\xe4,5,\xb5g/dL\n"}, {}),
        ("encoding.half_a_surrogate", {"odd.csv": b"\xff\xfe\x00\xd8A\x00,\x00"}, {}),
        ("encoding.half_a_surrogate_beside_one", {"odd.csv": b"\xff\xfe\x00\xd8A\x00,\x00", "l.csv": one}, {}),
        ("encoding.utf16_half_a_character", {"odd.csv": b"\xff\xfeD\x00a"}, {}),
        ("encoding.utf16_ends_in_a_first_half", {"odd.csv": b"\xff\xfeD\x00\x00\xd8"}, {}),
        ("encoding.windows_line_ends", {"l.csv": one.replace("\n", "\r\n")}, {}),
        ("encoding.old_mac_line_ends", {"l.csv": one.replace("\n", "\r")}, {}),
        # delimiters
        ("delimiter.tie_of_semicolon_and_comma", {"l.csv": "Date;Test;Value,a,b\n2025-03-14;A;5\n"}, {}),
        ("delimiter.tie_of_tab_and_comma", {"l.csv": "Date\tTest\tValue,a,b\n2025-03-14\tA\t5\n"}, {}),
        ("delimiter.quoted_ones_dont_count", {"l.csv": 'Date;"Test, name, long, here";Value\n2025-03-14;A;5\n'}, {}),
        ("delimiter.none_at_all", {"l.csv": "Date\n2025-03-14\n"}, {}),
        ("delimiter.sep_bar", {"l.csv": "sep=|\nDate|Test|Value\n2025-03-14|A, B|5\n"}, {}),
        ("delimiter.sep_in_capitals", {"l.csv": "SEP=;\nDate;Test;Value;a,b,c,d,e\n2025-03-14;A;5;x\n"}, {}),
        ("delimiter.sep_quoted", {"l.csv": '"sep=;"\nDate;Test;Value\n2025-03-14;A;5\n'}, {}),
        ("delimiter.sep_tab_after_a_blank_line", {"l.csv": "\nsep=\t\nDate\tTest\tValue\n2025-03-14\tA\t5\n"}, {}),
        # quotes, and characters that end no line
        ("quotes.text_after_a_quoted_cell", {"l.csv": 'Date,Test,Value\n2025-03-14,"b"c,5\n'}, {}),
        ("quotes.a_space_before_a_quote", {"l.csv": 'Date,Test,Value\n2025-03-14, "b",5\n'}, {}),
        ("quotes.blank_lines", {"l.csv": "\nDate,Test,Value\n\n2025-03-14,A,5\n\n\n2025-03-15,A,6\n"}, {}),
        ("quotes.left_open_to_the_end", {"l.csv": 'Date,Test,Value\n2025-03-14,A,5\n2025-03-15,"A,6\n2025-03-16,A,7\n'}, {}),
        ("quotes.a_stray_one_above_the_names",
         {"l.csv": 'Export of 5" discs\nDate,Test,Value\n' + "2025-03-14,A,5\n" * 12}, {}),
        ("quotes.odd_characters",
         {"l.csv": "Date,Test,Value\n2025-03-14,A\x00B\x0bC\x85D\u2028E,5\n"}, {}),
        ("quotes.a_cell_of_131072_characters",
         {"l.csv": [("Date,Test,Value,Note\n2025-03-14,A,5,", 1), ("\u00fc", 131072), ("\n", 1)]}, {}),
        ("quotes.a_cell_of_131073_characters",
         {"l.csv": [("Date,Test,Value,Note\n2025-03-14,A,5,", 1), ("\u00fc", 131073), ("\n", 1)]}, {}),
        ("quotes.a_header_cell_too_long",
         {"l.csv": [("Date,Test,Value,", 1), ("n", 131073), ("\n2025-03-14,A,5,\n", 1)]}, {}),
        # the header row
        ("header.the_tenth_row", {"l.csv": "a title\n" * 9 + one}, {}),
        ("header.the_eleventh_row", {"l.csv": "a title\n" * 10 + one}, {}),
        ("header.a_name_of_200_characters", {"l.csv": _rows("Date,Test,Value," + "u" * 200, [("2025-03-14", "A", "5", "x")])}, {}),
        ("header.notes_at_200_characters",
         {"l.csv": _rows(f"Date,Test,Value ({'n' * 192})", [("2025-03-14", "A", "5")])}, {}),
        ("header.notes_past_200_characters",
         {"l.csv": _rows(f"Date,Test,Value ({'n' * 193})", [("2025-03-14", "A", "5")])}, {}),
        ("header.two_columns", {"l.csv": "Date,Test\n2025-03-14,A\n"}, {}),
        ("header.no_names_above_the_results", {"l.csv": "2025-03-14,Ferritin,12\n2025-03-15,Ferritin,13\n"}, {}),
        ("header.the_template", {"template.csv": "Date,Test,Value,Unit,Reference range,Flag,Panel\r\n"
                                 "2025-03-14,Hemoglobin,14.2,g/dL,13.5 - 17.5,,CBC\r\n"
                                 "2025-03-14,LDL Cholesterol,131,mg/dL,<100,H,Lipid panel\r\n"}, {}),
        ("header.the_row_naming_more", {"l.csv": "Date,Value,a,b,c\nDate,Test,Unit\n"}, {}),
        ("header.two_names_under_a_wider_title",
         {"l.csv": "Lab,report,for,Robin\nDate,Test,Number\n2025-03-14,A,5\nx,y,z,w\n"}, {}),
        ("header.a_month_and_a_number_alone", {"l.csv": "Jan 2025,Ferritin,12\n"}, {}),
        ("header.twelve_columns_found",
         {"l.csv": ",".join(f"Col {i}" for i in range(12)) + "\n" + ",".join("x" * 12) + "\n"}, {}),
        ("files.capital_extension", {"L.CSV": "When,What,How much\n2025-03-14,A,1\n"}, {}),
        # the score
        ("score.the_three", {"l.csv": "Date,Test,Value\n"}, {}),
        ("score.with_a_unit", {"l.csv": "Date,Test,Value,Unit\n"}, {}),
        ("score.with_a_range", {"l.csv": "Date,Test,Value,Range\n"}, {}),
        ("score.with_low_and_high", {"l.csv": "Date,Test,Value,Low\n"}, {}),
        ("score.with_only_high", {"l.csv": "Date,Test,Value,High\n"}, {}),
        ("score.with_a_flag", {"l.csv": "Date,Test,Value,Flag\n"}, {}),
        ("score.two_of_the_three", {"l.csv": "Date,Test,Unit\n"}, {}),
        ("score.one_of_the_three", {"l.csv": "Date,Other,Unit\n"}, {}),
        ("score.the_best_file", {"a.csv": "Date,Test,Value\n", "b.csv": HEAD, "c.csv": "When,What,Much\n"}, {}),
        # numbers, what follows them, ranges and flags
        ("value.commas_are_decimal", {"l.csv": _values(["4,5", "0,500", "1,250", "12,500", "1.234,5", "<0,05"])}, {}),
        ("value.commas_group_thousands", {"l.csv": _values(["4.5", "0,500", "1,250", "1,234.5", "1,234,567"])}, {}),
        ("value.commas_unknown", {"l.csv": _values(["1,250", "2.345", "1.2E-3", "140"])}, {}),
        ("value.commas_both_ways", {"l.csv": _values(["1,5", "1.5", "1,250"])}, {}),
        ("value.quoted_decimals_in_a_comma_file",
         {"l.csv": _values(['"4,5"', '"0,500"', '"1,250"'], head="Date,Test,Value,Unit", delimiter=",")}, {}),
        ("value.quoted_decimals_beside_points",
         {"l.csv": _values(['"4,5"', "4.5"], head="Date,Test,Value,Unit", delimiter=",")}, {}),
        ("value.whole_from_the_float",
         {"l.csv": _values(["12345678901234567890", "-0", "5.0", "5", "+5", "007", "1e3", "1e400", "nan", "inf",
                            "\u0661\u0662", ".5", "5."])}, {}),
        ("value.comparators",
         {"l.csv": _values(["<5", ">5", "<=5", ">=5", "=<5", "=>5", "\u22645", "\u22655", "< 5", "<<5"])}, {}),
        ("value.after_the_number", {"l.csv": _values(
            ["5.2 mg/dL", "18.1 H", "18.1 g/dL H", "H 18.1", "18.1 H mg/dL", "2 L", "600 mg/dL H", "9 or 90", "1l g/dL",
             "1.5 x10^3", "2 fasting", "5.2mg/dL", "5 Critical High", "5 (A)", "5 *", "1 of 3", "2+ casts", "1O.2",
             "3 /hpf", "90 mL/min/1.73 m2", "4 " + "w " * 8, "4 " + "x" * 80], unit="")}, {}),
        ("value.after_the_number_with_a_unit", {"l.csv": _values(
            ["5 mg/dL", "5 mg/dl H", "5 H", "2 L", "5 g/L", "5 MG / DL"])}, {}),
        ("value.one_unit_spelled_two_ways", {"l.csv": _values(["140 mEq/L", "140 meq/l H"], unit="mmol/L", test="Sodium")}, {}),
        ("value.text", {"l.csv": _values(["Negative", "positive", "trace", "see note", "N/A", "-", "--", "abc"])}, {}),
        ("range.every_form", {"l.csv": _rows("Date;Test;Value;Reference range", [
            (f"2025-03-{i + 1:02d}", f"Probe {i}", "100", r) for i, r in enumerate(
                ["13.5 - 17.5", "13,5 - 17,5", "13.5-17.5", "13.5 to 17.5", "<100", "<=100", "up to 100", ">100",
                 ">=60", "=>60", "< OR = 5", "> OR = 5", "less than or equal to 5", "greater than 5", "(0-4)",
                 "[0 - 4]", "(0-4) (x)", "adult 0-4", "see note 2", "-", "0 - 4 mg/dL", "-2.5 - 2.5", "4 - 1",
                 "\u2265 90", "70\u201399"])], ";")}, {}),
        ("range.thousands_unread", {"l.csv": _rows("Date;Test;Value;Range;Low;High", [
            ("2025-03-14", "A", "4.5", "<0,500", "0,500", "x1"), ("2025-03-15", "A", "5", "", "3", "8"),
            ("2025-03-16", "A", "2", "", "3", ""), ("2025-03-17", "A", "9", "", "", "8"),
            ("2025-03-18", "A", "5", "1-2", "3", "8"), ("2025-03-19", "F", "10", "<5", "", "10")], ";")}, {}),
        ("flag.every_word", {"l.csv": _rows("Date,Test,Value,Range,Flag", [
            (f"2025-03-{i + 1:02d}", "Probe", v, "1-10", f) for i, (v, f) in enumerate(
                [(v, f) for v in ("20", "5") for f in ("H", "L", "HH", "LL", "A", "Abnormal", "High", "low", "Critical",
                                                       "N", "Normal", "yes", "no", "Y", "*", "(H)", "H*", "??")][:28])])}, {}),
        ("flag.at_the_edge", {"l.csv": _rows("Date,Test,Value,Range", [
            (f"2025-03-{i + 1:02d}", f"Probe {i}", v, r) for i, (v, r) in enumerate(
                [("100", "<100"), ("100", "<=100"), ("100", "up to 100"), ("60", ">60"), ("60", ">= 60"),
                 ("<5", "<5"), (">5", ">5"), ("<5", "1-10"), (">200", "10-100"), ("<1", "1-10")])])}, {}),
        # dates and times
        ("date.every_form", {"l.csv": _dates(
            ["2025-03-14", "2025/3/14", "2025.03.14", "20250316", "202503161030", "20250316103015", "20250316T1030",
             "2025/03/15 07:05", "2025-03-17T08:00:00Z", "2025-03-18 08:00:00+0100", "2025-03-19T08:00:00.123-05:00",
             "14 March 2025", "14 Mar. 2025 2:30 PM", "14-Mar-25", "March 14th, 2025", "Mar 1, 2025 12:00 a.m.",
             "3/14/2025 12:00 PM", "14.03.2025 14h30", "14.03.2025, 8.15", "14/03/2025 25:00", "14/03/2025 13:00 PM",
             "14/03/2025 noon", "31/31/2025", "29.02.2024", "29.02.2025", "31/04/2025", "01/01/69", "01/01/70",
             "0000-01-01", "14/13/2025", "2025-13-01", "14 Xyz 2025", "not a date"])}, {}),
        # offsets about the day that importers.check allows either way, one a file
        *((f"date.offset_{name}", {"l.csv": _dates([f"2025-03-14T08:30{offset}"])}, {})
          for name, offset in (("a_day_ahead", "+24:00"), ("a_day_behind", "-24:00"), ("ninety_nine", "+99:99"),
                               ("under_a_day", "+23:59"), ("sixty_minutes", "+02:60"))),
        ("date.a_time_column", {"l.csv": _rows("Date,Time,Test,Value", [
            ("2025-03-14", t, f"Probe {i}", "5") for i, t in enumerate(["08:30", "8:30 PM", "12:15 am", "24:00", "x", ""])])}, {}),
        ("date.slash_unsettled", {"l.csv": _dates(["03/04/2025", "05/06/2025"])}, {}),
        ("date.dash_unsettled", {"l.csv": _dates(["03-04-2025"])}, {}),
        ("date.dots_unsettled", {"l.csv": _dates(["03.04.2025"])}, {}),
        ("date.settled_month_first", {"l.csv": _dates(["03/04/2025", "03/14/2025"])}, {}),
        ("date.settled_day_first", {"l.csv": _dates(["03/04/2025", "14/03/2025"])}, {}),
        ("date.a_mix", {"l.csv": _dates(["03/04/2025", "03/14/2025", "14/03/2025", "04/04/2025"])}, {}),
        ("date.a_zero_is_no_example", {"l.csv": _dates(["0/5/2026", "03/04/2025"])}, {}),
    ]
    unsettled = {"l.csv": _dates(["03/04/2025", "05.06.2025", "07-08-2025"])}
    out += [(f"date.preferring_{name}", unsettled, {"prefer": word})
            for name, word in (("month_first", MONTH_FIRST), ("day_first", DAY_FIRST))]
    out += [("date.answered", unsettled, {"prefer": MONTH_FIRST, "dates": {"l.csv": {
        "/": DAY_FIRST, ".": MONTH_FIRST, "-": "neither"}}}),
            ("date.answered_for_another_file", unsettled, {"dates": {"m.csv": {"/": DAY_FIRST}}})]
    return out


def _said():
    """[(name, files, choices)] of parse: every refusal and warning in the importer's own words."""
    one = HEAD + ROW
    odd = "When,What,How much,Measured in\n2025-06-01,Magnesium,1.9,mg/dL\n"
    named = {"date": "When", "test": "What", "value": "How much"}
    two = "Datum,Analyse,Ergebnis\n2025-03-14,Kalium,4.1\n"

    def row(line=0, headers=("Datum", "Analyse", "Ergebnis")):
        return {"l.csv": {"line": line, "headers": list(headers)}}

    wide = ",".join(f"Extra {i}" for i in range(15))
    many = ",".join(str(i) for i in range(15))
    out = [
        ("raise.a_column_not_in_the_file", {"odd.csv": odd}, {"mapping": {"date": 9, "test": 1, "value": 2}}),
        ("raise.a_column_before_the_first", {"odd.csv": odd}, {"mapping": {"date": -1, "test": 1, "value": 2}}),
        ("raise.no_column_called_that", {"odd.csv": odd}, {"mapping": {**named, "date": "Wann"}}),
        ("raise.not_the_row_matched", {"l.csv": two}, {"mapping": {"l.csv": DTV}, "header_rows": row(1)}),
        ("raise.not_the_names_matched", {"l.csv": two}, {"mapping": {"l.csv": DTV}, "header_rows": row(0, ("Datum", "Analyse", "Wert"))}),
        ("raise.a_row_past_the_end", {"l.csv": two}, {"mapping": {"l.csv": DTV}, "header_rows": row(99)}),
        ("raise.empty", {"e.csv": ""}, {}),
        ("raise.no_column_for_three", {"odd.csv": odd}, {}),
        ("raise.no_column_for_one", {"x.csv": "Date,Test,Units\n2025-01-01,A,mg\n"}, {}),
        ("raise.no_column_names_found", {"x.csv": ",,,\n"}, {}),
        ("raise.too_narrow_to_match", {"x.csv": "When,What\n1,2\n"}, {}),
        ("raise.every_file", {"a.csv": odd, "b.csv": ""}, {}),
        ("raise.no_spreadsheet", {"notes.pdf": "%PDF"}, {}),
        ("raise.a_cell_too_long", {"l.csv": [("Date,Test,Value\n2025-03-14,A,", 1), ("9", 131073), ("\n", 1)]}, {}),
        ("raise.no_result", {"e.csv": "Date,Test,Value\n2025-01-01,A,\n"}, {}),
        ("raise.header_and_nothing_else", {"e.csv": "Date,Test,Value\n"}, {}),
        ("said.not_read", {"a.csv": one, "b.csv": odd}, {}),
        ("said.one_line_above", {"l.csv": "Name,Robin (fictional),DOB\n" + one}, {}),
        ("said.seven_lines_above", {"l.csv": "Name,Robin (fictional),DOB\n" * 7 + one}, {}),
        ("said.seven_rows_inside_a_quote",
         {"l.csv": 'Date,Test,Value,Note\n2025-03-01,A,1,"open\n' + "2025-03-02,A,2,\n" * 7}, {}),
        ("said.a_second_table", {"l.csv": "Date,Test,Value\n2025-03-14,A,1\nTest,Date,Value\nA,2025-03-15,2\n"}, {}),
        ("said.a_second_table_of_one_row", {"l.csv": "Date,Test,Value\n2025-03-14,A,1\nTest,Date,Value\n"}, {}),
        ("said.two_columns_could_be_one_part",
         {"l.csv": "Date,Collected,Test,Value,Result\n2025-03-14,2025-03-13,A,1,2\n"}, {}),
        ("said.fifteen_columns_could_be_one_part",
         {"l.csv": "Date,Test,Value" + ",Value" * 15 + "\n2025-03-14,A,1" + ",2" * 15 + "\n"}, {}),
        ("said.a_mix_of_dates", {"l.csv": _dates(["03/04/2025", "03/14/2025", "14/03/2025"])}, {}),
        ("said.every_reason_once", {"l.csv": "Date,Test,Value\n2025-03-14,A,1\n2025-03-14,,1\n,A,1\n31/31/2025,A,1\n"
                                             "2025-03-15,A,\nDate,Test,Value\n2025-03-16,A,4,1\n"}, {}),
        ("said.every_reason_seven_times", {"l.csv": "Date,Test,Value\n2025-03-14,A,1\n" + "".join(
            r * 7 for r in ("2025-03-14,,1\n", ",A,1\n", "31/31/2025,A,1\n", "2025-03-15,A,\n", "Date,Test,Value\n",
                            "2025-03-16,A,4,1\n"))}, {}),
        ("said.one_of_each_kept", {"l.csv": _rows("Date;Test;Value;Range", [
            ("2025-03-14", "A", "1,250", ""), ("2025-03-16", "A", "140", "see 2"),
            ("2025-03-17", "A", "abc", "")], ";")}, {}),
        ("said.seven_of_each_kept", {"l.csv": _rows("Date;Test;Value;Range", [
            (f"2025-03-{i + 1:02d}", f"P{i}", "1,250", "") for i in range(7)] + [
            (f"2025-04-{i + 1:02d}", f"P{i}", "140", "see 2") for i in range(7)] + [
            (f"2025-05-{i + 1:02d}", f"P{i}", "abc", "") for i in range(7)], ";")}, {}),
        ("said.one_value_may_go_on", {"l.csv": "Date,Test,Value\n2025-03-14,Natrium,140,12\n2025-03-15,Kalium,5,fasting\n"}, {}),
        ("said.two_values_may_go_on",
         {"l.csv": "Date,Test,Value\n2025-03-14,Natrium,140,12\n2025-03-15,Kalium,5,13\n2025-03-16,Kalium,6,fasting\n"}, {}),
        ("said.a_comma_unsettled", {"l.csv": _values(["1,250", "140"])}, {}),
        ("said.appeared_twice", {"l.csv": one + ROW, "m.csv": one}, {}),
        ("said.appeared_once_twice", {"l.csv": one + ROW}, {}),
        ("said.cancelled_and_two_patients", {"l.csv": _rows("Date,Test,Value,Result status,Patient name", [
            (f"2025-03-{i + 1:02d}", "A", "5", s, p) for i, (s, p) in enumerate(
                [("cancelled", "Robin (fictional)")] * 7 + [("not cancelled", "Lee (fictional)"), ("final", "")])])}, {}),
        ("said.one_cancelled_and_one_patient", {"l.csv": _rows("Date,Test,Value,Status,MRN", [
            ("2025-03-14", "A", "5", "Entered in error", "7"), ("2025-03-15", "A", "5", "Final", "7")])}, {}),
        ("said.a_name_column_with_the_test_matched", {"l.csv": _rows("Date,Analyte,Value,Name", [
            ("2025-03-14", "A", "5", "Robin (fictional)"), ("2025-03-15", "A", "5", "Lee (fictional)")])},
         {"mapping": {"l.csv": DTV}}),
        ("said.another_column", {"l.csv": "Date,Test,Value,Comment\n2025-03-14,A,1,fasting\n"}, {}),
        ("said.fifteen_other_columns", {"l.csv": f"Date,Test,Value,{wide}\n2025-03-14,A,1,{many}\n"}, {}),
        ("said.columns_without_a_name", {"l.csv": "Date,Test,Value,,\n2025-03-14,A,1,x,y\n"}, {}),
        ("mapping.by_header", {"odd.csv": odd}, {"mapping": {**named, "unit": "Measured in"}}),
        ("mapping.by_header_evened_out", {"odd.csv": odd}, {"mapping": {"date": " when ", "test": "WHAT", "value": "How   much"}}),
        ("mapping.by_index", {"odd.csv": odd}, {"mapping": DTV}),
        ("mapping.for_each_file", {"odd.csv": odd, "l.csv": one}, {"mapping": {"odd.csv": DTV}}),
        ("mapping.nothing_named", {"l.csv": one}, {"mapping": {"unit": "", "flag": None, "other": "x", "panel": "Test"}}),
        ("mapping.over_known_names", {"l.csv": one}, {"mapping": {"test": "Flag", "flag": "Test"}}),
        ("mapping.empty", {"l.csv": one}, {"mapping": {}}),
        ("mapping.the_row_matched", {"l.csv": "a title\n" + two}, {"mapping": {"l.csv": DTV}, "header_rows": row(1)}),
    ]
    return out


def _layout(i, extra=""):
    return f"Date,Lab test,Number,Note {i}{extra}\n2025-03-14,Hemoglobin,14.2,x\n"


def _matching():
    """[(call, name, files, choices)]: the mapper's offer, and remembered layouts."""
    was = ["Datum", "Analyse", "Ergebnis #", "Ergebnis %"]

    def saved(headers, n=7):
        return {"id": n, "headers": headers, "columns": {"0": "date", "1": "test", "2": "value"}}

    file = {"l.csv": ",".join(was) + "\n2025-03-14,Kalium,4.1,x\n"}
    long = ["Datum", "Analyse", "E" * 200]
    out = [("match", "layout.the_same_row", file, {"saved": [saved(was)]}),
           ("match", "layout.the_signs_swapped", file, {"saved": [saved(was[:2] + was[:1:-1])]}),
           ("match", "layout.a_column_fewer", file, {"saved": [saved(was[:3])]}),
           ("match", "layout.the_later_of_two", file, {"saved": [saved(was, 1), saved(was, 2)]}),
           ("match", "layout.none_kept", file, {"saved": []}),
           ("match", "layout.not_to_be_matched", {"l.csv": "Notes\nHello\n"}, {"saved": [saved(was)]}),
           ("match", "layout.a_name_cut_at_200",
            {"l.csv": ",".join(long) + "\n2025-03-14,Kalium,4.1\n"}, {"saved": [saved(long)]})]
    three = {f"{i:02d}.csv": _layout(i) for i in range(3)}
    out.append(("match", "layout.two_of_three_kept", three,
                {"saved": [saved(["Date", "Lab test", "Number", f"Note {i}"], i + 1) for i in (0, 2)]}))
    for n in (10, 11):
        files = {f"{i:02d}.csv": _layout(i) for i in range(n)}
        kept = [saved(["Date", "Lab test", "Number", f"Note {i}"], i + 1) for i in range(n)]
        out += [("sniff", f"layouts.{n}", files, {}), ("match", f"layouts.{n}_none_kept", files, {"saved": []}),
                ("match", f"layouts.{n}_all_kept", files, {"saved": kept})]
    for n in (3, 500, 501):
        head = ",".join(["When", "What", "How much"] + [f"c{i}" for i in range(n - 3)])
        out.append(("sniff", f"sniff.{n}_columns", {"l.csv": head + "\n2025-03-14,A,1\n"}, {}))
    out += [
        ("sniff", "sniff.two_columns", {"l.csv": "When,What\n1,2\n"}, {}),
        ("sniff", "sniff.long_names_and_cells",
         {"l.csv": f"{'n' * 81},What,How much\n" + f"{'c' * 61},A,1\n" * 7}, {}),
        ("sniff", "sniff.guesses", {"l.csv": "Colection date,Test namee,Resullt,Unit,Unit,Referance range,Ref. Lo [x],"
                                             "Value (numeric),Flag\n2025-03-14,A,1,a,b,c,d,e,f\n"}, {}),
        ("sniff", "sniff.a_guess_without_the_notes",
         {"l.csv": "When,What,Resullt (as printed by the machine)\n2025-03-14,A,1\n"}, {}),
        ("sniff", "sniff.one_row_of_names_in_two_files",
         {"a.csv": "When,What,How much\n2025-03-14,A,1\n", "b.csv": "x\nWhen,What,How much\n2025-03-15,B,2\n2025-03-16,C,3\n"}, {}),
        ("sniff", "sniff.no_data_row", {"l.csv": "When,What,How much\n"}, {}),
        ("sniff", "sniff.one_file_with_no_data_row",
         {"a.csv": "When,What,How much\n2025-03-14,A,1\n", "b.csv": "When,What,How much\n\n,,\n"}, {}),
        ("sniff", "sniff.not_spreadsheets_alone", {"a.csv": "When,What,How much\n1,2,3\n", "b.pdf": "x"}, {}),
        ("sniff", "sniff.a_file_left_beside",
         {"a.csv": "When,What,How much\n2025-03-14,A,1\n", "._a.csv": b"\x00\x05\x16\x07"}, {}),
    ]
    return out


# ---------------------------------------------------------------- the made-up files

_HEADS = [["Datum", "Analyse", "Ergebnis", "Urteil", "Notiz"], ["Drawn on", "Investigation", "Outcome", "Unit", "Notes"],
          ["When", "What", "How much", "Low", "High"], ["Dato", "Pr\u00f8ve", "Svar", "", "Merknad"],
          ["Date", "Test", "Value", "Unit", "Reference range", "Flag"],
          ["Collected", "Time", "Analyte", "Result", "Units", "Low", "High", "Flag", "Panel", "Lab", "LOINC"]]
_MONTHS = ["Jan", "Feb", "March", "Apr", "May", "June", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_TESTS = ["Kalium", "Sodium", "Hemoglobin", "HGB", "Glucose", "Creatinine", "Platelet Count", "CRP", "Zorb"]
_UNITS = ["", "mg/dL", "g/dL", "mmol/L", "K/uL", "x10^3/uL", "%", "U/L", "\u00b5mol/L", "mEq/L", "ng/mL", "mIU/L", "fL", "pg",
          "mm/hr", "mL/min/1.73 m2", "x10E3/uL", "10^9/L", "\u03bcg/L"]
_PANELS = ["", "CBC", "Lipid panel", "Urinalysis", "CMP", "CMP + UA", "Urine", "CSF panel", "Thyroid"]
_TIMES = ["", "08:30", "8:30 PM", "x", "14h30", "8.15", "7:05 AM", "12:00 a.m.", "23:59:59.5"]
_VALUES = ["4", "4.1", "4,1", "negativ", "<5", ">200", "12 H", "1,250", "0,500", "5.2 mg/dL", "18,1 g/dL H", "1O.2",
           "9 or 90", "140", "7.0", "Positive"]
_RANGES = ["", "3.5 - 5.1", "3,5 - 5,1", "<100", ">= 60", "(0-4)", "adult 0-4", "up to 40", "13.5-17.5"]
_FLAGS = ["", "", "H", "L", "A", "Critical High", "low", "normal", "N", "?"]
_WORDS = ["", "", "low", "high", "normal", "abnormal", "min", "ok", "H"]


def _ordinal(d):
    return "th" if d in (11, 12, 13) else {1: "st", 2: "nd", 3: "rd"}.get(d % 10, "th")


def _date(rnd, i):
    y, m, d = 2000 + i, rnd.randint(1, 12), rnd.choice([1, 4, 11, 12, 13, 28, rnd.randint(1, 28)])
    s = rnd.choice(["-", "/", "."])
    forms = [f"{y}-{m:02d}-{d:02d}"] * 4 + [
        f"{y}{s}{m}{s}{d}", f"{y}{m:02d}{d:02d}", f"{y}{m:02d}{d:02d}0830", f"{y}-{m:02d}-{d:02d}T08:30:00Z",
        f"{y}-{m:02d}-{d:02d} 14:05+01:00", f"{m}{s}{d}{s}{y}", f"{d:02d}{s}{m:02d}{s}{y}", f"{d:02d}{s}{m:02d}{s}{y % 100:02d}",
        f"{d} {_MONTHS[m - 1]} {y}", f"{_MONTHS[m - 1]} {d}, {y}", f"{_MONTHS[m - 1]} {d}{_ordinal(d)} {y}",
        f"{y}-{m:02d}-{d:02d} {rnd.choice(_TIMES[1:])}", f"{d:02d}.{m:02d}.{y} {rnd.choice(_TIMES[1:])}", f"{d}-{_MONTHS[m - 1]}-{y % 100:02d} 8:15 PM", "31/31/2025"]
    return rnd.choice(forms)


def _cell(rnd, d, text):
    """A cell as a file writes it: quoted where it holds the delimiter, but now and then not, as some files are."""
    return f'"{text}"' if d in text and rnd.random() < 0.8 else text


def _made_up(rnd):
    """One made-up spreadsheet: (its text, the choices a person makes for it). Titles, blank lines, sep=, any delimiter,
    words like "low" in the results, rows without a date, a test or a value, the header again, footers, notes over two
    lines, more than 16 KB, units, ranges, flags, every form of date, quoted commas and a second table."""
    d = rnd.choice(",;\t")
    at = rnd.randrange(len(_HEADS))
    head = _HEADS[at]
    above = rnd.choice([[], [], ["Lab export"], ["Lab export" + d * 4, ""], ["", ""], [f"sep={d}"], [f"sep={d}", "Lab export"],
                        [d.join(["Name", "Robin (fictional)", "DOB", "1990-01-01", ""])]])
    rows = []
    for i in range(rnd.randint(1, 30)):
        kind = rnd.choice(["good"] * 9 + ["none", "date", "test", "value", "head", "foot", "twice"] if i else ["good"])
        day, note = _date(rnd, i), rnd.choice(["", "", "x" * rnd.choice([5, 2900]), '"two\nlines"', "normal", '"a, b; c"'])
        test, value, unit = rnd.choice(_TESTS), rnd.choice(_VALUES), rnd.choice(_UNITS)
        low, high = rnd.choice(["", "3.5", "3,5", "10"]), rnd.choice(["", "5.1", "17,5", "100"])
        if kind in ("date", "none"):
            day = ""
        if kind in ("test", "none"):
            test = ""
        if kind in ("value", "none"):
            value = ""
        value = _cell(rnd, d, value)
        if at == 4:
            cells = [day, test, value, unit, _cell(rnd, d, rnd.choice(_RANGES)), rnd.choice(_FLAGS)]
        elif at == 5:
            cells = [day, rnd.choice(_TIMES), test, value, unit, low, high, rnd.choice(_FLAGS),
                     rnd.choice(_PANELS), rnd.choice(["", "Northfield Lab (made up)"]),
                     rnd.choice(["", "", "718-7", "2823-3"])]
        else:
            cells = [day, test, value] + [[rnd.choice(_WORDS), note], [unit, note], [low, high], [rnd.choice(_WORDS), note]][at]
        if kind == "head":
            cells = head
        elif kind == "foot":
            cells = ["Ende"] + [""] * (len(head) - 1)
        elif kind == "none":
            cells = [""] * len(head)
        rows.append(d.join(cells))
        if kind == "twice":
            rows.append(d.join(cells))
    if rnd.random() < 0.06:   # a second table, its date and test swapped, or the same again
        order = list(range(len(head)))
        if rnd.random() < 0.7:
            first, second = (0, 2) if at == 5 else (0, 1)
            order[first], order[second] = order[second], order[first]
        rows += ["", d.join(head[k] for k in order)]
        rows += [d.join(["2025-03-14", "Kalium", "4", "mmol/L"][:len(head)]) for _ in range(rnd.randint(1, 3))]
    body = "\n".join(above + [d.join(head)] + rows) + rnd.choice(["", "\n", "\n\n"])
    choices = {}
    if at < 4:
        choices = {"mapping": {"l.csv": DTV}, "header_rows": "sniffed"}
    if rnd.random() < 0.15:
        choices["prefer"] = rnd.choice([MONTH_FIRST, DAY_FIRST])
    if rnd.random() < 0.1:
        choices["dates"] = {"l.csv": {rnd.choice("/.-"): rnd.choice([MONTH_FIRST, DAY_FIRST])}}
    return body, choices


def corpus(seed=SEED, count=COUNT):
    """[(number, text, choices)], the same for one seed and count."""
    rnd = random.Random(seed)
    return [(n, *_made_up(rnd)) for n in range(count)]


def _big():
    """[(name, files)]: one result, then lines with nothing in them, far more than a result's file has: rows of empty
    cells, as a spreadsheet program leaves behind, or blank lines."""
    head = "Date,Time,Test,Value,Unit,Reference range,Low,High,Flag,Panel,Lab,LOINC\n"
    first = head + "2025-03-14,,Hemoglobin,14.2,g/dL,,,,,,,\n"
    return [("empty_rows", {"l.csv": [(first, 1), ("," * 11 + "\n", 1_040_000)]}),
            ("blank_lines", {"l.csv": [(first, 1), ("\n", 2_100_000)]})]


def cases():
    given = [(call, name, files, choices) for call, name, files, choices in TESTS]
    for name, files, choices in _reading():
        # the two 50 MB uploads are read whole by parse alone, and recognising asked of one of them
        asked = ("detect", "reads", "sniff", "refusal")
        if name in ("files.larger_than_fifty_megabytes", "files.one_too_large_beside_one"):
            asked = ("detect",) if name == "files.larger_than_fifty_megabytes" else ()
        given += [(call, name, files, {}) for call in asked]
        given.append(("parse", name, files, choices))
    given += [("parse", name, files, choices) for name, files, choices in _said()]
    given += [("parse", name, files, choices) for name, files, choices in _text_after() + _numbers() + _shapes()]
    given += _matching() + _spellings()
    # the phone app quotes the column names a refusal lists
    given += [(call, name + ".phone", files, {**choices, "edition": "phone"}) for call, name, files, choices in given
              if (call == "refusal" or name.startswith("raise.")) and choices.get("edition") != "phone"]
    out = [Case(f"csv/{call}/{name}", call, files, choices) for call, name, files, choices in given]
    out += [Case(f"csv/big/{name}", "parse", files, {}) for name, files in _big()]
    for n, text, choices in corpus():
        out.append(Case(f"csv/corpus/{n:04d}-parse", "parse", {"l.csv": text}, choices))
        out.append(Case(f"csv/corpus/{n:04d}-sniff", "sniff", {"l.csv": text}, {}))
    return out
