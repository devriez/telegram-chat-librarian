"""Reconstruct topics entirely from local, public vocabulary."""

import json

TOPICS = dict(
    enumerate(
        """
Gewerbeanmeldung Gewerbeummeldung Abmeldung
Gewerbebetrieb Einkommensteuer
Freie Berufe selbständige Arbeit
Steuerliche Erfassung Anzeigepflicht
Steueridentifikationsnummer
Wirtschafts-Identifikationsnummer
Umsatzsteuer-Identifikationsnummer
Kleinunternehmer Umsatzgrenze Steuerbefreiung
EU grenzüberschreitend Meldeverfahren
Rechnungen Pflichtangaben
Kleinbetragsrechnungen
Rechnungsnummer elektronische Rechnung
Aufbewahrungsfrist Rechnungen
Unberechtigter Steuerausweis
Vorsteuerabzug
Steuerschuld Leistungsempfänger Reverse Charge
Ort der sonstigen Leistung
Zusammenfassende Meldung
Umsatzsteuer-Voranmeldung Besteuerungsverfahren
Dauerfristverlängerung
Sondervorauszahlung
Istbesteuerung vereinnahmte Entgelte
Einkommensteuer Vorauszahlungen
Gewinnermittlung Betriebsausgaben Einnahmenüberschussrechnung
Zufluss Abfluss Einnahmen Ausgaben
Absetzung für Abnutzung
Einspruch Frist
Einspruch Einlegung Form
Steuerstundung
Verspätungszuschlag
Jobcenter Einstiegsgeld
Eingliederung Selbständige Darlehen Zuschüsse Sachgüter
Gründungszuschuss Arbeitslosigkeit
Voraussetzungen Anspruch
Höhe Dauer Förderung
Betriebsnummer Arbeitgeber
Familienversicherung
Krankenversicherung freiwillige Mitglieder Beiträge
Rentenversicherung Versicherungspflicht Selbständige
Aufenthaltserlaubnis selbständige Tätigkeit
Handwerksrolle Meister Ausnahmebewilligung
Industrie- und Handelskammer Beiträge Befreiung
Künstlersozialversicherung Mindesteinkommen
Verpackungen Registrierung Hersteller
Impressum Anbieterkennzeichnung
Gewerbesteuer Freibetrag Steuermessbetrag
Gewerbesteuer Hebesatz
Unfallversicherung Mitteilungspflicht Unternehmer
Statusfeststellung Beschäftigung Scheinselbständigkeit
Steuererklärung Abgabefrist
Umsatzsteuer Steuersätze
Umsatzsteuer Befreiung
Gewerbeerlaubnis
Einkommensteuer Tarif
Buchführung Aufbewahrung Unterlagen
ELSTER Einzelunternehmen Freiberufler Fragebogen Auswahl zuständiges Finanzamt Ort der Leitung
ELSTER Unternehmensgründung Steuernummer Fragebogen innerhalb Frist Post
ELSTER Registrierung E-Mail Zertifikatsdatei vollwertiges Benutzerkonto
BMF E-Rechnung B2B B2G Leitweg-ID
BMF E-Rechnung Formate XML XRechnung ZUGFeRD EN 16931 PDF
BMF E-Rechnung Empfang Kleinunternehmer E-Mail-Postfach Ausnahmen
BMF E-Rechnung Visualisierung lesbar ELSTER
Bundesagentur Jobcenter Einstiegsgeld Voraussetzungen hauptberuflich Rechtsanspruch
Jobcenter Einstiegsgeld Unterlagen Geschäftsplan Finanzierungsplan
Einstiegsgeld Dauer Höhe Anrechnung Grundsicherungsgeld
Bundesagentur Gründungszuschuss Phase 1 Phase 2 Dauer Höhe Antrag
Gründungszuschuss Arbeitslosengeld Voraussetzungen Restanspruch 150 Tage
Deutsche Rentenversicherung Clearingstelle Statusfeststellung Antrag Online-Formular
DRV Statusfeststellungsverfahren Antrag beide Vertragsparteien Auftraggeber Auftragnehmer
DRV Statusfeststellungsverfahren Dauer beschleunigen Unterlagen
ELSTER Anleitung Anlage EÜR Zeilen Betriebseinnahmen Betriebsausgaben
Jobcenter Anlage EKS vorläufige abschließende Erklärung Betriebseinnahmen Betriebsausgaben
Techniker Krankenkasse Selbstständige Beiträge Einkommen nachweisen Einkommensteuerbescheid
SGB II § 11b Jobcenter Absetzbeträge Freibetrag Erwerbseinkommen
SGB II § 41a Jobcenter vorläufige Entscheidung abschließende Feststellung Erstattung
AO § 108 Fristen und Termine Samstag Sonntag Feiertag
AO § 122 Bekanntgabe Verwaltungsakt Steuerbescheid Zugang Post
EStG § 7g Investitionsabzugsbeträge Sonderabschreibungen kleine und mittlere Betriebe
UStG § 18j OSS One Stop Shop innergemeinschaftlicher Fernverkauf besonderes Besteuerungsverfahren
DRV Scheinselbstständigkeit erkennen Weisungen Auftraggeber unternehmerisches Risiko
Techniker Krankenkasse nebenberuflich selbstständig Beschäftigung Krankenversicherung
Techniker Krankenkasse Beitrag reduzieren sinkender Gewinn Krankengeld Selbstständige
""".strip().splitlines(),
        1,
    )
)
MENU = json.dumps(TOPICS, ensure_ascii=False)


def topic(ids: list[int]) -> str:
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= 3
        or any(type(i) is not int or i not in TOPICS for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("Invalid public topic")
    return " ".join(TOPICS[i] for i in ids)


# Distinguish sections within long agency FAQs with fixed public terms.
# Voyage still ranks the remaining passages and breaks lexical ties.
GUIDE_HINTS = {
    71: ("elster_euer", "Betriebsausgaben|Betriebseinnahmen"),
    72: ("ba_eks", "vorläufig|abschließend"),
    73: ("tk_income", "Einkommensteuerbescheid"),
    80: ("drv_status", "unternehmerische Risiko|Weisungen"),
    81: ("tk_side", "nebenberuflich selbstständig"),
    82: ("tk_reduce", "Gewinn|Krankengeld"),
    56: ("elster", "Leitung"),
    57: ("elster_start", "Fragebogen"),
    58: ("elster_start", "Zertifikat"),
    59: ("bmf", "Leitweg"),
    60: ("bmf", "ZUGFeRD ab Version|einfaches PDF"),
    61: ("bmf", "Postfach|Ausnahmen für den Empfang"),
    62: ("bmf", "Visualisierung"),
    63: ("ba", "Voraussetzungen"),
    64: ("ba", "Geschäftsplan"),
    65: ("ba", "angerechnet"),
    66: ("ba_grant", "Phase 2 beantragen|zweiten Phase"),
    67: ("ba_grant", "Restanspruch|150 Tage"),
    68: ("drv", "Online-Formular"),
    69: ("drv_faq", "Vertragsparteien"),
    70: ("drv_faq", "beschleunigt"),
}
