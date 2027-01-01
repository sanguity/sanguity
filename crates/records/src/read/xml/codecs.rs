//! Python's codecs as an XML declaration can name them, and what each gives the parser (Python 3.12.16)

/// What a codec gives
#[derive(Clone, Copy)]
pub enum Codec {
    /// A byte each: what the bytes from 128 are, by [`UPPER`]
    Single(usize),
    /// `hz`: the first set, but `~` is no character
    Hz,
    /// More than one byte to a character
    Multi,
    /// A character the parser reads XML by is elsewhere
    Refused,
    /// No text encoding
    NotText,
}

/// By Python's module name, each with what it gives: the number of its set in [`UPPER`], or a word for [`Codec`]'s other
/// kinds
pub const CODECS: &str = "\
    ascii:0 base64_codec:nottext big5:multi big5hkscs:multi bz2_codec:nottext charmap:1 cp037:refused cp1006:2 \
    cp1026:refused cp1125:3 cp1140:refused cp1250:4 cp1251:5 cp1252:6 cp1253:7 cp1254:8 cp1255:9 cp1256:10 \
    cp1257:11 cp1258:12 cp273:refused cp424:refused cp437:13 cp500:refused cp720:14 cp737:15 cp775:16 cp850:17 \
    cp852:18 cp855:19 cp856:20 cp857:21 cp858:22 cp860:23 cp861:24 cp862:25 cp863:26 cp864:refused cp865:27 \
    cp866:28 cp869:29 cp874:30 cp875:refused cp932:multi cp949:multi cp950:multi euc_jis_2004:multi \
    euc_jisx0213:multi euc_jp:multi euc_kr:multi gb18030:multi gb2312:multi gbk:multi hex_codec:nottext \
    hp_roman8:31 hz:hz idna:nottext iso2022_jp:0 iso2022_jp_1:0 iso2022_jp_2:0 iso2022_jp_2004:0 iso2022_jp_3:0 \
    iso2022_jp_ext:0 iso2022_kr:multi iso8859_1:1 iso8859_10:32 iso8859_11:33 iso8859_13:34 iso8859_14:35 \
    iso8859_15:36 iso8859_16:37 iso8859_2:38 iso8859_3:39 iso8859_4:40 iso8859_5:41 iso8859_6:42 iso8859_7:43 \
    iso8859_8:44 iso8859_9:45 johab:multi koi8_r:46 koi8_t:47 koi8_u:48 kz1048:49 latin_1:1 mac_arabic:refused \
    mac_croatian:50 mac_cyrillic:51 mac_farsi:refused mac_greek:52 mac_iceland:53 mac_latin2:54 mac_roman:55 \
    mac_romanian:56 mac_turkish:57 mbcs:nottext oem:nottext palmos:58 ptcp154:59 punycode:nottext \
    quopri_codec:nottext raw_unicode_escape:1 rot_13:nottext shift_jis:multi shift_jis_2004:multi \
    shift_jisx0213:multi tis_620:60 undefined:nottext unicode_escape:1 utf_16:multi utf_16_be:multi utf_16_le:multi \
    utf_32:multi utf_32_be:multi utf_32_le:multi utf_7:multi utf_8:0 utf_8_sig:0 uu_codec:nottext \
    zlib_codec:nottext \
";

/// Python's other names for them, each with the module's
pub const ALIASES: &str = "\
    037:cp037 1026:cp1026 1125:cp1125 1140:cp1140 1250:cp1250 1251:cp1251 1252:cp1252 1253:cp1253 1254:cp1254 \
    1255:cp1255 1256:cp1256 1257:cp1257 1258:cp1258 273:cp273 424:cp424 437:cp437 500:cp500 646:ascii 775:cp775 \
    850:cp850 852:cp852 855:cp855 857:cp857 858:cp858 860:cp860 861:cp861 862:cp862 863:cp863 864:cp864 865:cp865 \
    866:cp866 869:cp869 8859:latin_1 932:cp932 936:gbk 949:cp949 950:cp950 ansi:mbcs ansi_x3.4_1968:ascii \
    ansi_x3.4_1986:ascii ansi_x3_4_1968:ascii arabic:iso8859_6 asmo_708:iso8859_6 base64:base64_codec \
    base_64:base64_codec big5_hkscs:big5hkscs big5_tw:big5 bz2:bz2_codec chinese:gb2312 cp1051:hp_roman8 \
    cp1361:johab cp154:ptcp154 cp367:ascii cp65001:utf_8 cp819:latin_1 cp866u:cp1125 cp936:gbk cp_gr:cp869 \
    cp_is:cp861 csHPRoman8:hp_roman8 csascii:ascii csbig5:big5 csibm037:cp037 csibm1026:cp1026 csibm273:cp273 \
    csibm424:cp424 csibm500:cp500 csibm855:cp855 csibm857:cp857 csibm858:cp858 csibm860:cp860 csibm861:cp861 \
    csibm863:cp863 csibm864:cp864 csibm865:cp865 csibm866:cp866 csibm869:cp869 csiso2022jp:iso2022_jp \
    csiso2022kr:iso2022_kr csiso58gb231280:gb2312 csisolatin1:latin_1 csisolatin2:iso8859_2 csisolatin3:iso8859_3 \
    csisolatin4:iso8859_4 csisolatin5:iso8859_9 csisolatin6:iso8859_10 csisolatinarabic:iso8859_6 \
    csisolatincyrillic:iso8859_5 csisolatingreek:iso8859_7 csisolatinhebrew:iso8859_8 cskoi8r:koi8_r \
    cspc775baltic:cp775 cspc850multilingual:cp850 cspc862latinhebrew:cp862 cspc8codepage437:cp437 cspcp852:cp852 \
    csptcp154:ptcp154 csshiftjis:shift_jis cyrillic:iso8859_5 cyrillic_asian:ptcp154 dbcs:mbcs ebcdic_cp_be:cp500 \
    ebcdic_cp_ca:cp037 ebcdic_cp_ch:cp500 ebcdic_cp_he:cp424 ebcdic_cp_nl:cp037 ebcdic_cp_us:cp037 \
    ebcdic_cp_wt:cp037 ecma_114:iso8859_6 ecma_118:iso8859_7 elot_928:iso8859_7 euc_cn:gb2312 \
    euc_jis2004:euc_jis_2004 euccn:gb2312 eucgb2312_cn:gb2312 eucjis2004:euc_jis_2004 eucjisx0213:euc_jisx0213 \
    eucjp:euc_jp euckr:euc_kr gb18030_2000:gb18030 gb2312_1980:gb2312 gb2312_80:gb2312 greek:iso8859_7 \
    greek8:iso8859_7 hebrew:iso8859_8 hex:hex_codec hkscs:big5hkscs hz_gb:hz hz_gb_2312:hz hzgb:hz ibm037:cp037 \
    ibm039:cp037 ibm1026:cp1026 ibm1051:hp_roman8 ibm1125:cp1125 ibm1140:cp1140 ibm273:cp273 ibm367:ascii \
    ibm424:cp424 ibm437:cp437 ibm500:cp500 ibm775:cp775 ibm819:latin_1 ibm850:cp850 ibm852:cp852 ibm855:cp855 \
    ibm857:cp857 ibm858:cp858 ibm860:cp860 ibm861:cp861 ibm862:cp862 ibm863:cp863 ibm864:cp864 ibm865:cp865 \
    ibm866:cp866 ibm869:cp869 iso2022jp:iso2022_jp iso2022jp_1:iso2022_jp_1 iso2022jp_2:iso2022_jp_2 \
    iso2022jp_2004:iso2022_jp_2004 iso2022jp_3:iso2022_jp_3 iso2022jp_ext:iso2022_jp_ext iso2022kr:iso2022_kr \
    iso646_us:ascii iso8859:latin_1 iso8859_1:latin_1 iso_2022_jp:iso2022_jp iso_2022_jp_1:iso2022_jp_1 \
    iso_2022_jp_2:iso2022_jp_2 iso_2022_jp_2004:iso2022_jp_2004 iso_2022_jp_3:iso2022_jp_3 \
    iso_2022_jp_ext:iso2022_jp_ext iso_2022_kr:iso2022_kr iso_646.irv_1991:ascii iso_8859_1:latin_1 \
    iso_8859_10:iso8859_10 iso_8859_10_1992:iso8859_10 iso_8859_11:iso8859_11 iso_8859_11_2001:iso8859_11 \
    iso_8859_13:iso8859_13 iso_8859_14:iso8859_14 iso_8859_14_1998:iso8859_14 iso_8859_15:iso8859_15 \
    iso_8859_16:iso8859_16 iso_8859_16_2001:iso8859_16 iso_8859_1_1987:latin_1 iso_8859_2:iso8859_2 \
    iso_8859_2_1987:iso8859_2 iso_8859_3:iso8859_3 iso_8859_3_1988:iso8859_3 iso_8859_4:iso8859_4 \
    iso_8859_4_1988:iso8859_4 iso_8859_5:iso8859_5 iso_8859_5_1988:iso8859_5 iso_8859_6:iso8859_6 \
    iso_8859_6_1987:iso8859_6 iso_8859_7:iso8859_7 iso_8859_7_1987:iso8859_7 iso_8859_8:iso8859_8 \
    iso_8859_8_1988:iso8859_8 iso_8859_9:iso8859_9 iso_8859_9_1989:iso8859_9 iso_celtic:iso8859_14 \
    iso_ir_100:latin_1 iso_ir_101:iso8859_2 iso_ir_109:iso8859_3 iso_ir_110:iso8859_4 iso_ir_126:iso8859_7 \
    iso_ir_127:iso8859_6 iso_ir_138:iso8859_8 iso_ir_144:iso8859_5 iso_ir_148:iso8859_9 iso_ir_157:iso8859_10 \
    iso_ir_166:tis_620 iso_ir_199:iso8859_14 iso_ir_226:iso8859_16 iso_ir_58:gb2312 iso_ir_6:ascii \
    jisx0213:euc_jis_2004 korean:euc_kr ks_c_5601:euc_kr ks_c_5601_1987:euc_kr ks_x_1001:euc_kr ksc5601:euc_kr \
    ksx1001:euc_kr kz_1048:kz1048 l1:latin_1 l10:iso8859_16 l2:iso8859_2 l3:iso8859_3 l4:iso8859_4 l5:iso8859_9 \
    l6:iso8859_10 l7:iso8859_13 l8:iso8859_14 l9:iso8859_15 latin:latin_1 latin1:latin_1 latin10:iso8859_16 \
    latin2:iso8859_2 latin3:iso8859_3 latin4:iso8859_4 latin5:iso8859_9 latin6:iso8859_10 latin7:iso8859_13 \
    latin8:iso8859_14 latin9:iso8859_15 mac_centeuro:mac_latin2 maccentraleurope:mac_latin2 \
    maccyrillic:mac_cyrillic macgreek:mac_greek maciceland:mac_iceland macintosh:mac_roman maclatin2:mac_latin2 \
    macroman:mac_roman macturkish:mac_turkish ms1361:johab ms932:cp932 ms936:gbk ms949:cp949 ms950:cp950 \
    ms_kanji:cp932 mskanji:cp932 pt154:ptcp154 quopri:quopri_codec quoted_printable:quopri_codec \
    quotedprintable:quopri_codec r8:hp_roman8 rk1048:kz1048 roman8:hp_roman8 rot13:rot_13 ruscii:cp1125 \
    s_jis:shift_jis s_jis_2004:shift_jis_2004 s_jisx0213:shift_jisx0213 shiftjis:shift_jis \
    shiftjis2004:shift_jis_2004 shiftjisx0213:shift_jisx0213 sjis:shift_jis sjis_2004:shift_jis_2004 \
    sjisx0213:shift_jisx0213 strk1048_2002:kz1048 thai:iso8859_11 tis620:tis_620 tis_620_0:tis_620 \
    tis_620_2529_0:tis_620 tis_620_2529_1:tis_620 u16:utf_16 u32:utf_32 u7:utf_7 u8:utf_8 u_jis:euc_jp uhc:cp949 \
    ujis:euc_jp unicode_1_1_utf_7:utf_7 unicodebigunmarked:utf_16_be unicodelittleunmarked:utf_16_le us:ascii \
    us_ascii:ascii utf:utf_8 utf16:utf_16 utf32:utf_32 utf7:utf_7 utf8:utf_8 utf8_ucs2:utf_8 utf8_ucs4:utf_8 \
    utf_16be:utf_16_be utf_16le:utf_16_le utf_32be:utf_32_be utf_32le:utf_32_le uu:uu_codec windows_1250:cp1250 \
    windows_1251:cp1251 windows_1252:cp1252 windows_1253:cp1253 windows_1254:cp1254 windows_1255:cp1255 \
    windows_1256:cp1256 windows_1257:cp1257 windows_1258:cp1258 x_mac_japanese:shift_jis x_mac_korean:euc_kr \
    x_mac_simp_chinese:gb2312 x_mac_trad_chinese:big5 zip:zlib_codec zlib:zlib_codec \
";

/// The 128 characters a set has for the bytes from 128; U+FFFF is no character
pub const UPPER: &[&str] = &[
    "\
        \u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\u{ffff}\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{a0}¡¢£¤¥¦§¨©ª«¬\u{ad}®¯°±\
        ²³´µ¶·¸¹º»¼½¾¿ÀÁÂÃÄÅÆÇÈÉÊËÌÍÎÏÐÑÒÓÔÕÖ×ØÙÚÛÜÝÞßàáâãäåæçèéêëìíîïðñòóôõö÷øùúûüýþÿ\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{a0}۰۱۲۳۴۵۶۷۸۹،\u{61b}\
        \u{ad}\u{61f}\u{fe81}\u{fe8d}\u{fe8e}\u{fe8e}\u{fe8f}\u{fe91}\u{fb56}\u{fb58}\u{fe93}\u{fe95}\u{fe97}\u{fb66}\
        \u{fb68}\u{fe99}\u{fe9b}\u{fe9d}\u{fe9f}\u{fb7a}\u{fb7c}\u{fea1}\u{fea3}\u{fea5}\u{fea7}\u{fea9}\u{fb84}\u{feab}\
        \u{fead}\u{fb8c}\u{feaf}\u{fb8a}\u{feb1}\u{feb3}\u{feb5}\u{feb7}\u{feb9}\u{febb}\u{febd}\u{febf}\u{fec1}\u{fec5}\
        \u{fec9}\u{feca}\u{fecb}\u{fecc}\u{fecd}\u{fece}\u{fecf}\u{fed0}\u{fed1}\u{fed3}\u{fed5}\u{fed7}\u{fed9}\u{fedb}\
        \u{fb92}\u{fb94}\u{fedd}\u{fedf}\u{fee0}\u{fee1}\u{fee3}\u{fb9e}\u{fee5}\u{fee7}\u{fe85}\u{feed}\u{fba6}\u{fba8}\
        \u{fba9}\u{fbaa}\u{fe80}\u{fe89}\u{fe8a}\u{fe8b}\u{fef1}\u{fef2}\u{fef3}\u{fbb0}\u{fbae}\u{fe7c}\u{fe7d}\
    ",
    "\
        АБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯабвгдежзийклмноп░▒▓│┤╡╢╖╕╣║╗╝╜╛┐└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀рстуфхцчшщъыьэюя\
        ЁёҐґЄєІіЇї·√№¤■\u{a0}\
    ",
    "\
        €\u{ffff}‚\u{ffff}„…†‡\u{ffff}‰Š‹ŚŤŽŹ\u{ffff}‘’“”•–—\u{ffff}™š›śťžź\u{a0}ˇ˘Ł¤Ą¦§¨©Ş«¬\u{ad}®Ż°±˛ł´µ¶·¸ąş»Ľ˝ľżŔÁÂ\
        ĂÄĹĆÇČÉĘËĚÍÎĎĐŃŇÓÔŐÖ×ŘŮÚŰÜÝŢßŕáâăäĺćçčéęëěíîďđńňóôőö÷řůúűüýţ˙\
    ",
    "\
        ЂЃ‚ѓ„…†‡€‰Љ‹ЊЌЋЏђ‘’“”•–—\u{ffff}™љ›њќћџ\u{a0}ЎўЈ¤Ґ¦§Ё©Є«¬\u{ad}®Ї°±Ііґµ¶·ё№є»јЅѕїАБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮ\
        Яабвгдежзийклмнопрстуфхцчшщъыьэюя\
    ",
    "\
        €\u{ffff}‚ƒ„…†‡ˆ‰Š‹Œ\u{ffff}Ž\u{ffff}\u{ffff}‘’“”•–—˜™š›œ\u{ffff}žŸ\u{a0}¡¢£¤¥¦§¨©ª«¬\u{ad}®¯°±²³´µ¶·¸¹º»¼½¾¿ÀÁÂ\
        ÃÄÅÆÇÈÉÊËÌÍÎÏÐÑÒÓÔÕÖ×ØÙÚÛÜÝÞßàáâãäåæçèéêëìíîïðñòóôõö÷øùúûüýþÿ\
    ",
    "\
        €\u{ffff}‚ƒ„…†‡\u{ffff}‰\u{ffff}‹\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}‘’“”•–—\u{ffff}™\u{ffff}›\u{ffff}\
        \u{ffff}\u{ffff}\u{ffff}\u{a0}΅Ά£¤¥¦§¨©\u{ffff}«¬\u{ad}®―°±²³΄µ¶·ΈΉΊ»Ό½ΎΏΐΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡ\u{ffff}ΣΤΥΦΧΨΩΪΫάέήί\
        ΰαβγδεζηθικλμνξοπρςστυφχψωϊϋόύώ\u{ffff}\
    ",
    "\
        €\u{ffff}‚ƒ„…†‡ˆ‰Š‹Œ\u{ffff}\u{ffff}\u{ffff}\u{ffff}‘’“”•–—˜™š›œ\u{ffff}\u{ffff}Ÿ\u{a0}¡¢£¤¥¦§¨©ª«¬\u{ad}®¯°±²³´\
        µ¶·¸¹º»¼½¾¿ÀÁÂÃÄÅÆÇÈÉÊËÌÍÎÏĞÑÒÓÔÕÖ×ØÙÚÛÜİŞßàáâãäåæçèéêëìíîïğñòóôõö÷øùúûüışÿ\
    ",
    "\
        €\u{ffff}‚ƒ„…†‡ˆ‰\u{ffff}‹\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}‘’“”•–—˜™\u{ffff}›\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\u{a0}¡¢£₪¥¦§¨©×«¬\u{ad}®¯°±²³´µ¶·¸¹÷»¼½¾¿\u{5b0}\u{5b1}\u{5b2}\u{5b3}\u{5b4}\u{5b5}\u{5b6}\u{5b7}\
        \u{5b8}\u{5b9}\u{ffff}\u{5bb}\u{5bc}\u{5bd}\u{5be}\u{5bf}\u{5c0}\u{5c1}\u{5c2}\u{5c3}\u{5f0}\u{5f1}\u{5f2}\
        \u{5f3}\u{5f4}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{5d0}\u{5d1}\u{5d2}\u{5d3}\u{5d4}\u{5d5}\
        \u{5d6}\u{5d7}\u{5d8}\u{5d9}\u{5da}\u{5db}\u{5dc}\u{5dd}\u{5de}\u{5df}\u{5e0}\u{5e1}\u{5e2}\u{5e3}\u{5e4}\u{5e5}\
        \u{5e6}\u{5e7}\u{5e8}\u{5e9}\u{5ea}\u{ffff}\u{ffff}\u{200e}\u{200f}\u{ffff}\
    ",
    "\
        €\u{67e}‚ƒ„…†‡ˆ‰\u{679}‹Œ\u{686}\u{698}\u{688}\u{6af}‘’“”•–—\u{6a9}™\u{691}›œ\u{200c}\u{200d}\u{6ba}\u{a0}،¢£¤¥¦\
        §¨©\u{6be}«¬\u{ad}®¯°±²³´µ¶·¸¹\u{61b}»¼½¾\u{61f}\u{6c1}\u{621}\u{622}\u{623}\u{624}\u{625}\u{626}\u{627}\u{628}\
        \u{629}\u{62a}\u{62b}\u{62c}\u{62d}\u{62e}\u{62f}\u{630}\u{631}\u{632}\u{633}\u{634}\u{635}\u{636}×\u{637}\
        \u{638}\u{639}\u{63a}\u{640}\u{641}\u{642}\u{643}à\u{644}â\u{645}\u{646}\u{647}\u{648}çèéêë\u{649}\u{64a}îï\
        \u{64b}\u{64c}\u{64d}\u{64e}ô\u{64f}\u{650}÷\u{651}ù\u{652}ûü\u{200e}\u{200f}\u{6d2}\
    ",
    "\
        €\u{ffff}‚\u{ffff}„…†‡\u{ffff}‰\u{ffff}‹\u{ffff}¨ˇ¸\u{ffff}‘’“”•–—\u{ffff}™\u{ffff}›\u{ffff}¯˛\u{ffff}\u{a0}\
        \u{ffff}¢£¤\u{ffff}¦§Ø©Ŗ«¬\u{ad}®Æ°±²³´µ¶·ø¹ŗ»¼½¾æĄĮĀĆÄÅĘĒČÉŹĖĢĶĪĻŠŃŅÓŌÕÖ×ŲŁŚŪÜŻŽßąįāćäåęēčéźėģķīļšńņóōõö÷ųłśūüż\
        ž˙\
    ",
    "\
        €\u{ffff}‚ƒ„…†‡ˆ‰\u{ffff}‹Œ\u{ffff}\u{ffff}\u{ffff}\u{ffff}‘’“”•–—˜™\u{ffff}›œ\u{ffff}\u{ffff}Ÿ\u{a0}¡¢£¤¥¦§¨©ª«\
        ¬\u{ad}®¯°±²³´µ¶·¸¹º»¼½¾¿ÀÁÂĂÄÅÆÇÈÉÊË\u{300}ÍÎÏĐÑ\u{309}ÓÔƠÖ×ØÙÚÛÜƯ\u{303}ßàáâăäåæçèéêë\u{301}íîïđñ\u{323}óôơö÷ø\
        ùúûüư₫ÿ\
    ",
    "\
        ÇüéâäàåçêëèïîìÄÅÉæÆôöòûùÿÖÜ¢£¥₧ƒáíóúñÑªº¿⌐¬½¼¡«»░▒▓│┤╡╢╖╕╣║╗╝╜╛┐└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀αßΓπΣσµτΦΘΩδ∞φε∩\
        ≡±≥≤⌠⌡÷≈°∙·√ⁿ²■\u{a0}\
    ",
    "\
        \u{80}\u{81}éâ\u{84}à\u{86}çêëèïî\u{8d}\u{8e}\u{8f}\u{90}\u{651}\u{652}ô¤\u{640}ûù\u{621}\u{622}\u{623}\u{624}£\
        \u{625}\u{626}\u{627}\u{628}\u{629}\u{62a}\u{62b}\u{62c}\u{62d}\u{62e}\u{62f}\u{630}\u{631}\u{632}\u{633}\u{634}\
        \u{635}«»░▒▓│┤╡╢╖╕╣║╗╝╜╛┐└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀\u{636}\u{637}\u{638}\u{639}\u{63a}\u{641}µ\u{642}\
        \u{643}\u{644}\u{645}\u{646}\u{647}\u{648}\u{649}\u{64a}≡\u{64b}\u{64c}\u{64d}\u{64e}\u{64f}\u{650}≈°∙·√ⁿ²■\
        \u{a0}\
    ",
    "\
        ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩαβγδεζηθικλμνξοπρσςτυφχψ░▒▓│┤╡╢╖╕╣║╗╝╜╛┐└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀ωάέήϊίόύϋώΆΈΉΊΌΎ\
        Ώ±≥≤ΪΫ÷≈°∙·√ⁿ²■\u{a0}\
    ",
    "\
        ĆüéāäģåćłēŖŗīŹÄÅÉæÆōöĢ¢ŚśÖÜø£Ø×¤ĀĪóŻżź”¦©®¬½¼Ł«»░▒▓│┤ĄČĘĖ╣║╗╝ĮŠ┐└┴┬├─┼ŲŪ╚╔╩╦╠═╬Žąčęėįšųūž┘┌█▄▌▐▀ÓßŌŃõÕµńĶķĻļņĒŅ’\
        \u{ad}±“¾¶§÷„°∙·¹³²■\u{a0}\
    ",
    "\
        ÇüéâäàåçêëèïîìÄÅÉæÆôöòûùÿÖÜø£Ø×ƒáíóúñÑªº¿®¬½¼¡«»░▒▓│┤ÁÂÀ©╣║╗╝¢¥┐└┴┬├─┼ãÃ╚╔╩╦╠═╬¤ðÐÊËÈıÍÎÏ┘┌█▄¦Ì▀ÓßÔÒõÕµþÞÚÛÙýÝ¯´\
        \u{ad}±‗¾¶§÷¸°¨·¹³²■\u{a0}\
    ",
    "\
        ÇüéâäůćçłëŐőîŹÄĆÉĹĺôöĽľŚśÖÜŤťŁ×čáíóúĄąŽžĘę¬źČş«»░▒▓│┤ÁÂĚŞ╣║╗╝Żż┐└┴┬├─┼Ăă╚╔╩╦╠═╬¤đĐĎËďŇÍÎě┘┌█▄ŢŮ▀ÓßÔŃńňŠšŔÚŕŰýÝţ´\
        \u{ad}˝˛ˇ˘§÷¸°¨˙űŘř■\u{a0}\
    ",
    "\
        ђЂѓЃёЁєЄѕЅіІїЇјЈљЉњЊћЋќЌўЎџЏюЮъЪаАбБцЦдДеЕфФгГ«»░▒▓│┤хХиИ╣║╗╝йЙ┐└┴┬├─┼кК╚╔╩╦╠═╬¤лЛмМнНоОп┘┌█▄Пя▀ЯрРсСтТуУжЖвВьЬ№\
        \u{ad}ыЫзЗшШэЭщЩчЧ§■\u{a0}\
    ",
    "\
        \u{5d0}\u{5d1}\u{5d2}\u{5d3}\u{5d4}\u{5d5}\u{5d6}\u{5d7}\u{5d8}\u{5d9}\u{5da}\u{5db}\u{5dc}\u{5dd}\u{5de}\u{5df}\
        \u{5e0}\u{5e1}\u{5e2}\u{5e3}\u{5e4}\u{5e5}\u{5e6}\u{5e7}\u{5e8}\u{5e9}\u{5ea}\u{ffff}£\u{ffff}×\u{ffff}\u{ffff}\
        \u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}®¬½¼\u{ffff}«»░▒▓│┤\u{ffff}\u{ffff}\u{ffff}©╣║╗╝\
        ¢¥┐└┴┬├─┼\u{ffff}\u{ffff}╚╔╩╦╠═╬¤\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}┘┌█▄¦\
        \u{ffff}▀\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}µ\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}¯´\u{ad}±‗¾¶§÷¸°¨·¹³²■\u{a0}\
    ",
    "\
        ÇüéâäàåçêëèïîıÄÅÉæÆôöòûùİÖÜø£ØŞşáíóúñÑĞğ¿®¬½¼¡«»░▒▓│┤ÁÂÀ©╣║╗╝¢¥┐└┴┬├─┼ãÃ╚╔╩╦╠═╬¤ºªÊËÈ\u{ffff}ÍÎÏ┘┌█▄¦Ì▀ÓßÔÒõÕµ\
        \u{ffff}×ÚÛÙìÿ¯´\u{ad}±\u{ffff}¾¶§÷¸°¨·¹³²■\u{a0}\
    ",
    "\
        ÇüéâäàåçêëèïîìÄÅÉæÆôöòûùÿÖÜø£Ø×ƒáíóúñÑªº¿®¬½¼¡«»░▒▓│┤ÁÂÀ©╣║╗╝¢¥┐└┴┬├─┼ãÃ╚╔╩╦╠═╬¤ðÐÊËÈ€ÍÎÏ┘┌█▄¦Ì▀ÓßÔÒõÕµþÞÚÛÙýÝ¯´\
        \u{ad}±‗¾¶§÷¸°¨·¹³²■\u{a0}\
    ",
    "\
        ÇüéâãàÁçêÊèÍÔìÃÂÉÀÈôõòÚùÌÕÜ¢£Ù₧ÓáíóúñÑªº¿Ò¬½¼¡«»░▒▓│┤╡╢╖╕╣║╗╝╜╛┐└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀αßΓπΣσµτΦΘΩδ∞φε∩\
        ≡±≥≤⌠⌡÷≈°∙·√ⁿ²■\u{a0}\
    ",
    "\
        ÇüéâäàåçêëèÐðÞÄÅÉæÆôöþûÝýÖÜø£Ø₧ƒáíóúÁÍÓÚ¿⌐¬½¼¡«»░▒▓│┤╡╢╖╕╣║╗╝╜╛┐└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀αßΓπΣσµτΦΘΩδ∞φε∩\
        ≡±≥≤⌠⌡÷≈°∙·√ⁿ²■\u{a0}\
    ",
    "\
        \u{5d0}\u{5d1}\u{5d2}\u{5d3}\u{5d4}\u{5d5}\u{5d6}\u{5d7}\u{5d8}\u{5d9}\u{5da}\u{5db}\u{5dc}\u{5dd}\u{5de}\u{5df}\
        \u{5e0}\u{5e1}\u{5e2}\u{5e3}\u{5e4}\u{5e5}\u{5e6}\u{5e7}\u{5e8}\u{5e9}\u{5ea}¢£¥₧ƒáíóúñÑªº¿⌐¬½¼¡«»░▒▓│┤╡╢╖╕╣║╗╝╜\
        ╛┐└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀αßΓπΣσµτΦΘΩδ∞φε∩≡±≥≤⌠⌡÷≈°∙·√ⁿ²■\u{a0}\
    ",
    "\
        ÇüéâÂà¶çêëèïî‗À§ÉÈÊôËÏûù¤ÔÜ¢£ÙÛƒ¦´óú¨¸³¯Î⌐¬½¼¾«»░▒▓│┤╡╢╖╕╣║╗╝╜╛┐└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀αßΓπΣσµτΦΘΩδ∞φε∩\
        ≡±≥≤⌠⌡÷≈°∙·√ⁿ²■\u{a0}\
    ",
    "\
        ÇüéâäàåçêëèïîìÄÅÉæÆôöòûùÿÖÜø£Ø₧ƒáíóúñÑªº¿⌐¬½¼¡«¤░▒▓│┤╡╢╖╕╣║╗╝╜╛┐└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀αßΓπΣσµτΦΘΩδ∞φε∩\
        ≡±≥≤⌠⌡÷≈°∙·√ⁿ²■\u{a0}\
    ",
    "\
        АБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯабвгдежзийклмноп░▒▓│┤╡╢╖╕╣║╗╝╜╛┐└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀рстуфхцчшщъыьэюя\
        ЁёЄєЇїЎў°∙·√№¤■\u{a0}\
    ",
    "\
        \u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}Ά\u{ffff}·¬¦‘’Έ―ΉΊΪΌ\u{ffff}\u{ffff}ΎΫ©Ώ²³ά£έήίϊΐόύΑΒΓΔΕΖΗ½ΘΙ«»░\
        ▒▓│┤ΚΛΜΝ╣║╗╝ΞΟ┐└┴┬├─┼ΠΡ╚╔╩╦╠═╬ΣΤΥΦΧΨΩαβγ┘┌█▄δε▀ζηθικλμνξοπρσςτ΄\u{ad}±υφχ§ψ΅°¨ωϋΰώ■\u{a0}\
    ",
    "\
        €\u{ffff}\u{ffff}\u{ffff}\u{ffff}…\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\u{ffff}‘’“”•–—\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{a0}กขฃคฅฆงจฉชซฌญฎฏฐฑฒณ\
        ดตถทธนบปผฝพฟภมยรฤลฦวศษสหฬอฮฯะ\u{e31}าำ\u{e34}\u{e35}\u{e36}\u{e37}\u{e38}\u{e39}\u{e3a}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}฿เแโใไๅๆ\u{e47}\u{e48}\u{e49}\u{e4a}\u{e4b}\u{e4c}\u{e4d}\u{e4e}๏๐๑๒๓๔๕๖๗๘๙๚๛\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{a0}ÀÂÈÊËÎÏ´ˋˆ¨˜ÙÛ₤¯Ýý°ÇçÑ\
        ñ¡¿¤£¥§ƒ¢âêôûáéóúàèòùäëöüÅîØÆåíøæÄìÖÜÉïßÔÁÃãÐðÍÌÓÒÕõŠšÚŸÿÞþ·µ¶¾—¼½ªº«■»±\u{ffff}\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{a0}ĄĒĢĪĨĶ§ĻĐŠŦŽ\u{ad}ŪŊ°ą\
        ēģīĩķ·ļđšŧž―ūŋĀÁÂÃÄÅÆĮČÉĘËĖÍÎÏÐŅŌÓÔÕÖŨØŲÚÛÜÝÞßāáâãäåæįčéęëėíîïðņōóôõöũøųúûüýþĸ\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{a0}กขฃคฅฆงจฉชซฌญฎฏฐฑฒณดตถ\
        ทธนบปผฝพฟภมยรฤลฦวศษสหฬอฮฯะ\u{e31}าำ\u{e34}\u{e35}\u{e36}\u{e37}\u{e38}\u{e39}\u{e3a}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}฿เแโใไๅๆ\u{e47}\u{e48}\u{e49}\u{e4a}\u{e4b}\u{e4c}\u{e4d}\u{e4e}๏๐๑๒๓๔๕๖๗๘๙๚๛\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{a0}”¢£¤„¦§Ø©Ŗ«¬\u{ad}®Æ°±\
        ²³“µ¶·ø¹ŗ»¼½¾æĄĮĀĆÄÅĘĒČÉŹĖĢĶĪĻŠŃŅÓŌÕÖ×ŲŁŚŪÜŻŽßąįāćäåęēčéźėģķīļšńņóōõö÷ųłśūüżž’\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{a0}Ḃḃ£ĊċḊ§Ẁ©ẂḋỲ\u{ad}®ŸḞḟ\
        ĠġṀṁ¶ṖẁṗẃṠỳẄẅṡÀÁÂÃÄÅÆÇÈÉÊËÌÍÎÏŴÑÒÓÔÕÖṪØÙÚÛÜÝŶßàáâãäåæçèéêëìíîïŵñòóôõöṫøùúûüýŷÿ\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{a0}¡¢£€¥Š§š©ª«¬\u{ad}®¯°±\
        ²³Žµ¶·ž¹º»ŒœŸ¿ÀÁÂÃÄÅÆÇÈÉÊËÌÍÎÏÐÑÒÓÔÕÖ×ØÙÚÛÜÝÞßàáâãäåæçèéêëìíîïðñòóôõö÷øùúûüýþÿ\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{a0}ĄąŁ€„Š§š©Ș«Ź\u{ad}źŻ°±\
        ČłŽ”¶·žčș»ŒœŸżÀÁÂĂÄĆÆÇÈÉÊËÌÍÎÏĐŃÒÓÔŐÖŚŰÙÚÛÜĘȚßàáâăäćæçèéêëìíîïđńòóôőöśűùúûüęțÿ\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{a0}Ą˘Ł¤ĽŚ§¨ŠŞŤŹ\u{ad}ŽŻ°ą\
        ˛ł´ľśˇ¸šşťź˝žżŔÁÂĂÄĹĆÇČÉĘËĚÍÎĎĐŃŇÓÔŐÖ×ŘŮÚŰÜÝŢßŕáâăäĺćçčéęëěíîďđńňóôőö÷řůúűüýţ˙\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{a0}Ħ˘£¤\u{ffff}Ĥ§¨İŞĞĴ\
        \u{ad}\u{ffff}Ż°ħ²³´µĥ·¸ışğĵ½\u{ffff}żÀÁÂ\u{ffff}ÄĊĈÇÈÉÊËÌÍÎÏ\u{ffff}ÑÒÓÔĠÖ×ĜÙÚÛÜŬŜßàáâ\u{ffff}äċĉçèéêëìíîï\
        \u{ffff}ñòóôġö÷ĝùúûüŭŝ˙\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{a0}ĄĸŖ¤ĨĻ§¨ŠĒĢŦ\u{ad}Ž¯°ą\
        ˛ŗ´ĩļˇ¸šēģŧŊžŋĀÁÂÃÄÅÆĮČÉĘËĖÍÎĪĐŅŌĶÔÕÖ×ØŲÚÛÜŨŪßāáâãäåæįčéęëėíîīđņōķôõö÷øųúûüũū˙\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{a0}ЁЂЃЄЅІЇЈЉЊЋЌ\u{ad}ЎЏАБ\
        ВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯабвгдежзийклмнопрстуфхцчшщъыьэюя№ёђѓєѕіїјљњћќ§ўџ\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{a0}\u{ffff}\u{ffff}\
        \u{ffff}¤\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}،\u{ad}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{61b}\u{ffff}\u{ffff}\u{ffff}\u{61f}\u{ffff}\
        \u{621}\u{622}\u{623}\u{624}\u{625}\u{626}\u{627}\u{628}\u{629}\u{62a}\u{62b}\u{62c}\u{62d}\u{62e}\u{62f}\u{630}\
        \u{631}\u{632}\u{633}\u{634}\u{635}\u{636}\u{637}\u{638}\u{639}\u{63a}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\
        \u{640}\u{641}\u{642}\u{643}\u{644}\u{645}\u{646}\u{647}\u{648}\u{649}\u{64a}\u{64b}\u{64c}\u{64d}\u{64e}\u{64f}\
        \u{650}\u{651}\u{652}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\u{ffff}\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{a0}‘’£€₯¦§¨©ͺ«¬\u{ad}\
        \u{ffff}―°±²³΄΅Ά·ΈΉΊ»Ό½ΎΏΐΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡ\u{ffff}ΣΤΥΦΧΨΩΪΫάέήίΰαβγδεζηθικλμνξοπρςστυφχψωϊϋόύώ\u{ffff}\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{a0}\u{ffff}¢£¤¥¦§¨©×«¬\
        \u{ad}®¯°±²³´µ¶·¸¹÷»¼½¾\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}‗\u{5d0}\u{5d1}\u{5d2}\u{5d3}\u{5d4}\u{5d5}\u{5d6}\
        \u{5d7}\u{5d8}\u{5d9}\u{5da}\u{5db}\u{5dc}\u{5dd}\u{5de}\u{5df}\u{5e0}\u{5e1}\u{5e2}\u{5e3}\u{5e4}\u{5e5}\u{5e6}\
        \u{5e7}\u{5e8}\u{5e9}\u{5ea}\u{ffff}\u{ffff}\u{200e}\u{200f}\u{ffff}\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{a0}¡¢£¤¥¦§¨©ª«¬\u{ad}®¯°±\
        ²³´µ¶·¸¹º»¼½¾¿ÀÁÂÃÄÅÆÇÈÉÊËÌÍÎÏĞÑÒÓÔÕÖ×ØÙÚÛÜİŞßàáâãäåæçèéêëìíîïğñòóôõö÷øùúûüışÿ\
    ",
    "\
        ─│┌┐└┘├┤┬┴┼▀▄█▌▐░▒▓⌠■∙√≈≤≥\u{a0}⌡°²·÷═║╒ё╓╔╕╖╗╘╙╚╛╜╝╞╟╠╡Ё╢╣╤╥╦╧╨╩╪╫╬©юабцдефгхийклмнопярстужвьызшэщчъЮАБЦДЕФГХИЙ\
        КЛМНОПЯРСТУЖВЬЫЗШЭЩЧЪ\
    ",
    "\
        қғ‚Ғ„…†‡\u{ffff}‰ҳ‹ҲҷҶ\u{ffff}Қ‘’“”•–—\u{ffff}™\u{ffff}›\u{ffff}\u{ffff}\u{ffff}\u{ffff}\u{ffff}ӯӮё¤ӣ¦§\u{ffff}\
        \u{ffff}\u{ffff}«¬\u{ad}®\u{ffff}°±²Ё\u{ffff}Ӣ¶·\u{ffff}№\u{ffff}»\u{ffff}\u{ffff}\u{ffff}©юабцдефгхийклмнопярст\
        ужвьызшэщчъЮАБЦДЕФГХИЙКЛМНОПЯРСТУЖВЬЫЗШЭЩЧЪ\
    ",
    "\
        ─│┌┐└┘├┤┬┴┼▀▄█▌▐░▒▓⌠■∙√≈≤≥\u{a0}⌡°²·÷═║╒ёє╔ії╗╘╙╚╛ґ╝╞╟╠╡ЁЄ╣ІЇ╦╧╨╩╪Ґ╬©юабцдефгхийклмнопярстужвьызшэщчъЮАБЦДЕФГХИЙ\
        КЛМНОПЯРСТУЖВЬЫЗШЭЩЧЪ\
    ",
    "\
        ЂЃ‚ѓ„…†‡€‰Љ‹ЊҚҺЏђ‘’“”•–—\u{ffff}™љ›њқһџ\u{a0}ҰұӘ¤Ө¦§Ё©Ғ«¬\u{ad}®Ү°±Ііөµ¶·ё№ғ»әҢңүАБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮ\
        Яабвгдежзийклмнопрстуфхцчшщъыьэюя\
    ",
    "\
        ÄÅÇÉÑÖÜáàâäãåçéèêëíìîïñóòôöõúùûü†°¢£§•¶ß®Š™´¨≠ŽØ∞±≤≥∆µ∂∑∏š∫ªºΩžø¿¡¬√ƒ≈Ć«Č…\u{a0}ÀÃÕŒœĐ—“”‘’÷◊\u{f8ff}©⁄€‹›Æ»–·‚„\
        ‰ÂćÁčÈÍÎÏÌÓÔđÒÚÛÙıˆ˜¯πË˚¸Êæˇ\
    ",
    "\
        АБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ†°Ґ£§•¶І®©™Ђђ≠Ѓѓ∞±≤≥іµґЈЄєЇїЉљЊњјЅ¬√ƒ≈∆«»…\u{a0}ЋћЌќѕ–—“”‘’÷„ЎўЏџ№Ёёяабвгдежзийк\
        лмнопрстуфхцчшщъыьэю€\
    ",
    "\
        Ä¹²É³ÖÜ΅àâä΄¨çéèêë£™îï•½‰ôö¦€ùûü†ΓΔΘΛΞΠß®©ΣΪ§≠°·Α±≤≥¥ΒΕΖΗΙΚΜΦΫΨΩάΝ¬ΟΡ≈Τ«»…\u{a0}ΥΧΆΈœ–―“”‘’÷ΉΊΌΎέήίόΏύαβψδεφγηιξ\
        κλμνοπώρστθωςχυζϊϋΐΰ\u{ad}\
    ",
    "\
        ÄÅÇÉÑÖÜáàâäãåçéèêëíìîïñóòôöõúùûüÝ°¢£§•¶ß®©™´¨≠ÆØ∞±≤≥¥µ∂∑∏π∫ªºΩæø¿¡¬√ƒ≈∆«»…\u{a0}ÀÃÕŒœ–—“”‘’÷◊ÿŸ⁄€ÐðÞþý·‚„‰ÂÊÁËÈÍ\
        ÎÏÌÓÔ\u{f8ff}ÒÚÛÙıˆ˜¯˘˙˚¸˝˛ˇ\
    ",
    "\
        ÄĀāÉĄÖÜáąČäčĆćéŹźĎíďĒēĖóėôöõúĚěü†°Ę£§•¶ß®©™ę¨≠ģĮįĪ≤≥īĶ∂∑łĻļĽľĹĺŅņŃ¬√ńŇ∆«»…\u{a0}ňŐÕőŌ–—“”‘’÷◊ōŔŕŘ‹›řŖŗŠ‚„šŚśÁŤťÍ\
        ŽžŪÓÔūŮÚůŰűŲųÝýķŻŁżĢˇ\
    ",
    "\
        ÄÅÇÉÑÖÜáàâäãåçéèêëíìîïñóòôöõúùûü†°¢£§•¶ß®©™´¨≠ÆØ∞±≤≥¥µ∂∑∏π∫ªºΩæø¿¡¬√ƒ≈∆«»…\u{a0}ÀÃÕŒœ–—“”‘’÷◊ÿŸ⁄€‹›ﬁﬂ‡·‚„‰ÂÊÁËÈÍ\
        ÎÏÌÓÔ\u{f8ff}ÒÚÛÙıˆ˜¯˘˙˚¸˝˛ˇ\
    ",
    "\
        ÄÅÇÉÑÖÜáàâäãåçéèêëíìîïñóòôöõúùûü†°¢£§•¶ß®©™´¨≠ĂȘ∞±≤≥¥µ∂∑∏π∫ªºΩăș¿¡¬√ƒ≈∆«»…\u{a0}ÀÃÕŒœ–—“”‘’÷◊ÿŸ⁄€‹›Țț‡·‚„‰ÂÊÁËÈÍ\
        ÎÏÌÓÔ\u{f8ff}ÒÚÛÙıˆ˜¯˘˙˚¸˝˛ˇ\
    ",
    "\
        ÄÅÇÉÑÖÜáàâäãåçéèêëíìîïñóòôöõúùûü†°¢£§•¶ß®©™´¨≠ÆØ∞±≤≥¥µ∂∑∏π∫ªºΩæø¿¡¬√ƒ≈∆«»…\u{a0}ÀÃÕŒœ–—“”‘’÷◊ÿŸĞğİıŞş‡·‚„‰ÂÊÁËÈÍ\
        ÎÏÌÓÔ\u{f8ff}ÒÚÛÙ\u{f8a0}ˆ˜¯˘˙˚¸˝˛ˇ\
    ",
    "\
        €\u{81}‚ƒ„…†‡ˆ‰Š‹Œ♦♣♥♠‘’“”•–—˜™š\u{9b}œ\u{9d}\u{9e}Ÿ\u{a0}¡¢£¤¥¦§¨©ª«¬\u{ad}®¯°±²³´µ¶·¸¹º»¼½¾¿ÀÁÂÃÄÅÆÇÈÉÊËÌÍÎÏÐÑ\
        ÒÓÔÕÖ×ØÙÚÛÜÝÞßàáâãäåæçèéêëìíîïðñòóôõö÷øùúûüýþÿ\
    ",
    "\
        ҖҒӮғ„…ҶҮҲүҠӢҢҚҺҸҗ‘’“”•–—ҳҷҡӣңқһҹ\u{a0}ЎўЈӨҘҰ§Ё©Ә«¬ӯ®Ҝ°ұІіҙө¶·ё№ә»јҪҫҝАБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯабвгдежзийк\
        лмнопрстуфхцчшщъыьэюя\
    ",
    "\
        \u{80}\u{81}\u{82}\u{83}\u{84}\u{85}\u{86}\u{87}\u{88}\u{89}\u{8a}\u{8b}\u{8c}\u{8d}\u{8e}\u{8f}\u{90}\u{91}\
        \u{92}\u{93}\u{94}\u{95}\u{96}\u{97}\u{98}\u{99}\u{9a}\u{9b}\u{9c}\u{9d}\u{9e}\u{9f}\u{ffff}กขฃคฅฆงจฉชซฌญฎฏฐฑฒณด\
        ตถทธนบปผฝพฟภมยรฤลฦวศษสหฬอฮฯะ\u{e31}าำ\u{e34}\u{e35}\u{e36}\u{e37}\u{e38}\u{e39}\u{e3a}\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}฿เแโใไๅๆ\u{e47}\u{e48}\u{e49}\u{e4a}\u{e4b}\u{e4c}\u{e4d}\u{e4e}๏๐๑๒๓๔๕๖๗๘๙๚๛\u{ffff}\u{ffff}\u{ffff}\
        \u{ffff}\
    ",
];
