"""apple_rewrite: documents, the record types to leave out, and what 0.4.2's importers/apple_health.without() writes
of each: the count and the bytes, or why it refuses. "recorded" rows are the repository's export, "without" rows
made-up documents, fixed first and seeded mixtures after. Documents and results are in base64."""
import base64
import os
import random

from pycompat_tables._labs import ROOT, line, server

CRATE = "records"
Q = "HKQuantityTypeIdentifier"
C = "HKCategoryTypeIdentifier"
CYCLE = [C.lower() + n for n in ("menstrualflow", "ovulationtestresult", "cervicalmucusquality",
                                 "intermenstrualbleeding", "sexualactivity")]
TYPES = [CYCLE, [C.lower() + "sexualactivity"], ["x"], [""]]
GONE = f'<Record type="{C}MenstrualFlow" value="1"/>'
KEPT = f'<Record type="{Q}StepCount" value="7"/>'


def doc(body, head='<?xml version="1.0" encoding="UTF-8"?>\n', root="HealthData"):
    return f"{head}<{root}>{body}</{root}>\n"


def fixed():
    """(name, document) pairs; a document is text, written as UTF-8, or bytes as they are"""
    inner = '<MetadataEntry key="k" value="v"/>'
    flow = f'<Record type="{C}MenstrualFlow">'
    bodies = {
        "none": "",
        "kept_alone": f"\n {KEPT}\n",
        "one": f"\n {KEPT}\n {GONE}\n {KEPT}\n",
        "first_and_last": GONE + KEPT + GONE,
        "only": GONE,
        "in_a_row": f"\n {GONE}\n {GONE}\n {GONE}\n",
        "with_children": f"\n {flow}\n  {inner}\n </Record>\n {KEPT}",
        "end_tag_with_spaces": f"\n {flow}{inner}</Record \n >\n{KEPT}",
        "empty_pair": f"\n {flow}</Record>\n{KEPT}",
        "self_closing_with_spaces": f'\n<Record type="{C}MenstrualFlow" />\n',
        "greater_than_in_a_value": f'\n<Record type="{C}MenstrualFlow" value="a>/>"></Record>x',
        "record_inside_record": f"\n {flow}\n  {KEPT}\n  {GONE}\n </Record>\n",
        "record_inside_kept_record": f'\n <Record type="{Q}StepCount">\n  {GONE}\n </Record>\n',
        "record_inside_another": f"\n <Correlation>\n  {GONE}\n </Correlation>\n <Other>{GONE}</Other>",
        "comment_before": f"\n <!-- a {GONE} -->{GONE}",
        "comment_and_space_before": f"\n <!-- a -->\n {GONE}\n <!-- b -->\n",
        "space_comment_record": f"\n <!-- a -->{GONE}",
        "comment_inside": f"\n {flow}<!-- </Record> --></Record>\nx",
        "instruction_before": f"\n <?made up?> {GONE}\n",
        "cdata_before": f"\n <![CDATA[x]]>\n {GONE}",
        "cdata_inside": f"\n {flow}<![CDATA[</Record>]]></Record>\n",
        "text_before": f"\n text {GONE}\n",
        "text_between": f"\n {KEPT}text\n {GONE}text",
        "reference_space": f"\n {KEPT}&#32;&#10; {GONE}",
        "reference_text": f"\n {KEPT}&amp; {GONE}",
        "wide_space": f"\n {KEPT}\u00a0\u2028 {GONE}",
        "tabs_and_returns": f"\r\n\t{KEPT}\r\n\t{GONE}\r\n\t{KEPT}\r{GONE}\r",
        "type_of_other_case": f'\n<Record type="{C.upper()}SEXUALACTIVITY"/>',
        "type_with_a_reference": f'\n<Record type="{C}Menstrual&#70;low"/>',
        "no_type": "\n<Record/>\n<Record value='1'/>\n",
        "empty_type": '\n<Record type=""/>',
        "other_name": f'\n<record type="{C}MenstrualFlow"/><Records type="{C}MenstrualFlow"/>',
        "prefixed_name": f'\n<a:Record type="{C}MenstrualFlow"/>\n<Record a:type="{C}MenstrualFlow"/>',
        "unbound_prefix": f"\n<a:b c:d='1'/>\n {GONE}",
        "odd_colons": f"\n<a:b:c d:e:f='1' :g='2'></a:b:c>\n<:x></:x>{GONE}",
        "instruction_with_a_colon": f"\n<?a:b c?>{GONE}",
        "namespace_declared": f'\n<Record xmlns="urn:x" type="{C}MenstrualFlow"/><Record xmlns:p="urn:y" p:type="1"/>',
        "same_name_twice_by_namespace": f'\n<a xmlns:p="u" xmlns:q="u" p:k="1" q:k="2"/>{GONE}',
        "reserved_prefixes": f'\n<a xmlns:xml="u" xmlns:xmlns="v" xmlns:p=""/>{GONE}',
        "non_ascii": f"\n<Record type='{Q}StepCount' sourceName='Z\u00fcrich \U0001f600'/>\n {GONE}\u00e9",
        "entity_word": '\n<!-- <!ENTITY -->',
        "undefined_entity": f"\n&nbsp;{GONE}",
        "mismatched": f"\n {GONE}\n <a></b>",
        "bad_character": f"\n {GONE}\n \x01",
        "half_way": f"\n {KEPT}\n {GONE}\n <Record type=\"",
    }
    made = {name: doc(body) for name, body in bodies.items()}
    made["other_root"] = doc(GONE, root="Anything")
    # a default namespace that reading with namespaces refuses
    made["xmlns_is_an_attribute"] = doc('<a xmlns="}"/><b xmlns="http://www.w3.org/2000/xmlns/"/>' + GONE)
    made["colons_before_the_root"] = "<?a:b c?>\n<:HealthData>" + GONE + "</:HealthData>"
    made["colons_in_the_doctype"] = doc(GONE, head="<!DOCTYPE :a [<!ELEMENT a:b:c (:d|e:f:g)*>"
                                       "<!ATTLIST :x y:z:w CDATA #IMPLIED>]>\n")
    made["root_is_a_record"] = f'<Record type="{C}MenstrualFlow"/>'
    made["root_holds_root"] = doc(GONE, root="Record")
    made["byte_order_mark"] = "\ufeff" + doc(f"\n {KEPT}\n {GONE}\n")
    made["latin_1"] = doc(f"\n <Record sourceName='Z\u00fcrich' type='{Q}StepCount'/>\n {GONE}\n",
                          head='<?xml version="1.0" encoding="ISO-8859-1"?>\n').encode("latin-1")
    made["windows_1252"] = doc(f"\n <a b='\u20ac'/> {GONE}\n",
                               head='<?xml version="1.0" encoding="windows-1252"?>\n').encode("cp1252")
    made["unknown_encoding"] = doc(GONE, head='<?xml version="1.0" encoding="nonsense"?>\n')
    made["no_declaration"] = doc(GONE, head="")
    made["doctype"] = doc(f"\n {GONE}\n", head='<!DOCTYPE HealthData [\n<!ELEMENT HealthData (Record*)>\n'
                          '<!ATTLIST Record type CDATA #REQUIRED>\n<!ELEMENT a:b EMPTY>\n]>\n')
    made["doctype_name_with_colons"] = doc(GONE, head="<!DOCTYPE a:b:c>\n")
    made["entity"] = doc(GONE, head='<!DOCTYPE HealthData [<!ENTITY a "b">]>\n')
    made["after_the_root"] = doc(GONE) + "<!-- end -->\n<?end?>\n"
    made["junk"] = doc(GONE) + "<a/>"
    made["cut_in_a_record_left_out"] = f"<HealthData>\n {flow}\n  {inner}"
    made["cut_in_the_root"] = f"<HealthData>\n {GONE}\n "
    made["empty_file"] = ""
    return list(made.items())


def mixed(rng):
    """A document of pieces in any order"""
    gaps = ["", "\n", "\n ", "\r\n\t", "  "]
    odd = ["<!-- c -->", "<?p?>", "<![CDATA[y]]>", "t", "&#32;", "&amp;", "\u00a0", "]", ">"]

    def element(depth):
        name = rng.choice(["Record", "Record", "Record", "Correlation", "a:b"])
        kind = rng.choice([C + "MenstrualFlow", C + "SexualActivity", Q + "StepCount", None])
        said = f" type='{kind}'" if kind else ""
        if depth > 2 or rng.random() < 0.6:
            return f"<{name}{said}{rng.choice(['', ' '])}/>"
        inside = "".join(rng.choice(gaps) + (element(depth + 1) if rng.random() < 0.6 else rng.choice(odd))
                         for _ in range(rng.randrange(3)))
        return f"<{name}{said}>{inside}{rng.choice(gaps)}</{name}>"

    body = "".join(rng.choice(gaps) + (element(1) if rng.random() < 0.7 else rng.choice(odd))
                   for _ in range(rng.randrange(1, 12)))
    made = doc(body + rng.choice(gaps), head=rng.choice(["", '<?xml version="1.0"?>\n']))
    # some stop half-way
    return made if rng.random() < 0.85 else made[:rng.randrange(len(made))]


def run(apple, raw, types):
    """What without() makes of the bytes, given whole: in small pieces, what of a run of text is blank follows where
    the pieces end"""
    out = bytearray()
    try:
        n = apple.without([raw], out.extend, set(types))
    except (ValueError, LookupError) as e:
        return {"error": str(e)}
    return {"n": n, "out": base64.b64encode(out).decode()}


def lines():
    server()
    from server.importers import apple_health as apple
    out = []

    def row(kind, name, raw, types):
        raw = raw.encode("utf-8") if isinstance(raw, str) else raw
        out.append(line(kind, [name, base64.b64encode(raw).decode(), types], run(apple, raw, types)))

    with open(os.path.join(ROOT, "tests", "fixtures", "apple_health", "apple_health_export", "export.xml"), "rb") as f:
        recorded = f.read()
    for types in TYPES[:3]:
        row("recorded", "export.xml", recorded, types)
        row("recorded", "cut short", recorded[:len(recorded) // 2], types)
    for name, text in fixed():
        for types in TYPES:
            row("without", name, text, types)
    rng = random.Random(24)
    for i in range(400):
        row("without", f"mixed {i}", mixed(rng), TYPES[i % 2])
    return out
