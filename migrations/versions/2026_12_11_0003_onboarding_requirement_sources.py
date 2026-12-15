"""Legal sources per onboarding requirement; remove internal spec tags from catalog texts.

Sources are the references [1]-[23] of PrimeFire_Onboarding_RH_Documentacion_4_Paises.pdf (p. 10),
mapped to each row of the country pages (pp. 2, 4, 6, 8). Rows are matched by country code, trade and title.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-11
"""

import sqlalchemy as sa
from alembic import op

from migrations.targets import ALL, applies_to

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

TARGETS = ALL

REFERENCES = {
    1: ("USCIS — Form I-9 and instructions", "https://www.uscis.gov/sites/default/files/document/forms/i-9instr.pdf"),
    2: ("IRS — Hiring employees", "https://www.irs.gov/businesses/small-businesses-self-employed/hiring-employees"),
    3: ("Hacienda PR — Form 499 R-4 / R-4.1", "https://hacienda.pr.gov/documentos/certificado-de-exencion-para-la-retencion-e-instrucciones-withholding-exemption-certificate-and-instructions-0"),
    4: ("IRS — Publication 15 (2026)", "https://www.irs.gov/publications/p15sp"),
    5: ("Departamento de Estado PR — Plumbers", "https://www.estado.pr.gov/juntas-examinadoras/maestros-y-oficiales-plomeros"),
    6: ("Departamento de Estado PR — Electricians (peritos)", "https://www.estado.pr.gov/juntas-examinadoras/peritos-electricistas"),
    7: ("Negociado de Bomberos PR — Permits", "https://www.bomberos.pr.gov/permisos"),
    8: ("OSHA — Outreach Training FAQs", "https://www.osha.gov/training/outreach/faq"),
    9: ("OSHA — 1926 construction standards", "https://www.osha.gov/laws-regs/regulations/standardnumber/1926"),
    10: ("TSS RD — FAQ", "https://tss.gob.do/preguntas-frecuentes/"),
    11: ("DGM RD — Temporary work residence", "https://migracion.gob.do/servicio/residencia-temporal-laboral-rt-3/"),
    12: ("DGII RD — IR-10, single withholding agent", "https://ayuda.dgii.gov.do/conversations/gastos-educativos/ca962-debo-elegir-un-agente-nico-de-retencin-si-poseo-ms-de-un-empleador/5f3c176f8cd858ce879d9288"),
    13: ("SIE RD — Electrician licenses", "https://sie.gob.do/servicio/expedicion-y-fiscalizacion-de-licencias-para-tecnicos-electricistas/"),
    14: ("RD Regulation 522-06 — Health and safety (secondary source)", "https://www.sclawyer.com.do/base-de-datos/decreto-522-06-reglamento-de-seguridad-y-salud-en-el-trabajo?lang=en"),
    15: ("Texas TDI — Fire alarm licensing", "https://tdi.texas.gov/Fire/information-fire-alarm-registration-license-test.html"),
    16: ("Texas TDI — Fire sprinkler licensing", "https://www.tdi.texas.gov/Fire/information-fire-sprinkler-registration-license-test.html"),
    17: ("Texas TSBPE — Plumbing license types", "https://tsbpe.texas.gov/license-types/"),
    18: ("Texas TDLR — Electrician licensing", "https://www.tdlr.texas.gov/electricians/apply/"),
    19: ("SAT MX — Press release 04-2026", "https://www.gob.mx/sat/prensa/aclara-sat-que-constancia-de-situacion-fiscal-no-es-requisito-para-emitir-factura-04-2026"),
    20: ("IMSS — Affiliation notices", "https://www.imss.gob.mx/tramites/imss02009"),
    21: ("STPS — NOM regulatory framework", "https://asinom.stps.gob.mx/centro/CentroMarcoNormativo.aspx"),
    22: ("STPS — Competency certificates", "https://www.stps.gob.mx/gobmx/masinfo/STPS_04_002.html"),
    23: ("INM — Work permit", "https://www.gob.mx/tramites/ficha/permiso-a-extranjeros-residentes-temporales-y-temporales-estudiantes-para-trabajar-en-mexico/INM795"),
}
CREDENTIALS = "Credentials and task evidence"
# (country code, trade or None, title) -> reference numbers from the PDF row.
ROW_SOURCES = {
    ("PR", None, "Form I-9"): [1],
    ("PR", None, "I-9 supporting documents"): [1],
    ("PR", None, "499 R-4 / R-4.1"): [3],
    ("PR", None, "Federal W-4"): [4],
    ("PR", None, "SSN"): [2],
    ("PR", "Plumber", CREDENTIALS): [5],
    ("PR", "Fire Sprinklers & Fire Alarms", CREDENTIALS): [5, 6, 7],
    ("PR", "Construction", CREDENTIALS): [8, 9],
    ("PR", "Electrical", CREDENTIALS): [6],
    ("DO", None, "Cédula / accepted identification"): [10],
    ("DO", None, "Work authorization"): [11],
    ("DO", None, "NSS, ARS and AFP"): [10],
    ("DO", None, "TSS/SUIR registration"): [10],
    ("DO", None, "IR-10"): [12],
    ("DO", "Fire Sprinklers & Fire Alarms", CREDENTIALS): [13],
    ("DO", "Construction", CREDENTIALS): [14],
    ("DO", "Electrical", CREDENTIALS): [13],
    ("US", None, "Form I-9 (English)"): [1],
    ("US", None, "I-9 supporting documents"): [1],
    ("US", None, "Federal W-4"): [2],
    ("US", None, "SSN"): [1, 2],
    ("US", "Plumber", CREDENTIALS): [17],
    ("US", "Fire Sprinklers & Fire Alarms", CREDENTIALS): [15, 16],
    ("US", "Construction", CREDENTIALS): [8, 9],
    ("US", "Electrical", CREDENTIALS): [18],
    ("MX", None, "CURP / NSS; RFC and fiscal data"): [19, 20],
    ("MX", None, "IMSS registration or re-entry"): [20],
    ("MX", None, "Immigration/work authorization"): [23],
    ("MX", "Plumber", CREDENTIALS): [21, 22],
    ("MX", "Fire Sprinklers & Fire Alarms", CREDENTIALS): [21, 22],
    ("MX", "Construction", CREDENTIALS): [21, 22],
    ("MX", "Electrical", CREDENTIALS): [21, 22],
}
# Internal spec tags that leaked into user-facing texts: old -> new.
REASONS = {
    "Only when the role requires driving (S6). Upload: Yes if triggered":
        "Only when the role requires driving. Upload: Yes if triggered",
    "Capture signed contract under S6; separate from employee upload progress under the current design. "
    "Upload: No in employee uploader; signed file held by HR":
        "Signed contract, tracked apart from the employee upload progress. Upload: No; signed file held by HR",
    "Only if a justified policy applies. Upload: No in this draft; HR handles the exception":
        "Only if a justified policy applies. Upload: No; HR handles the exception",
}

requirements = sa.table(
    "onboarding_catalog_requirements", sa.column("country_id"), sa.column("trade"), sa.column("title"),
    sa.column("reason"), sa.column("sources"), schema="dbo",
)
countries = sa.table("countries", sa.column("country_id"), sa.column("name"), schema="dbo")


def sources_text(numbers: list[int]) -> str:
    return "\n".join(f"[{n}] {REFERENCES[n][0]} — {REFERENCES[n][1]}" for n in numbers)


def set_reasons(mapping: dict[str, str]) -> None:
    for old, new in mapping.items():
        op.execute(requirements.update().where(requirements.c.reason == old).values(reason=new))


def upgrade() -> None:
    if not applies_to(*TARGETS):
        return
    op.add_column("onboarding_catalog_requirements", sa.Column("sources", sa.Unicode(1000)), schema="dbo")
    for (code, trade, title), numbers in ROW_SOURCES.items():
        country = sa.select(countries.c.country_id).where(countries.c.name == code).scalar_subquery()
        trade_match = requirements.c.trade.is_(None) if trade is None else requirements.c.trade == trade
        op.execute(requirements.update().where(
            requirements.c.country_id == country, trade_match, requirements.c.title == title,
        ).values(sources=sources_text(numbers)))
    set_reasons(REASONS)


def downgrade() -> None:
    if not applies_to(*TARGETS):
        return
    set_reasons({new: old for old, new in REASONS.items()})
    op.drop_column("onboarding_catalog_requirements", "sources", schema="dbo")
