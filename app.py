"""BatiMat - Factures & Devis : squelette Flask + PostgreSQL + PDF (ReportLab).

Lancement :
    pip install -r requirements.txt
    set PGPASSWORD=votre_mot_de_passe        (Windows)   /  export PGPASSWORD=...  (Linux/Mac)
    python app.py
Puis ouvrir http://127.0.0.1:5000
"""
import io
import os

import psycopg2
import psycopg2.extras
from flask import Flask, abort, redirect, render_template_string, request, send_file, url_for
from num2words import num2words
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

app = Flask(__name__)

DB = dict(
    host=os.getenv("PGHOST", "localhost"),
    port=os.getenv("PGPORT", "5432"),
    dbname=os.getenv("PGDATABASE", "batimat"),
    user=os.getenv("PGUSER", "postgres"),
    password=os.getenv("PGPASSWORD", ""),
)


def query(sql, params=None, one=False, commit=False):
    with psycopg2.connect(**DB, cursor_factory=psycopg2.extras.RealDictCursor) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            if commit:
                return None
            return cur.fetchone() if one else cur.fetchall()


def fcfa(x):
    return f"{int(x):,}".replace(",", " ") + " FCFA"


# ----------------------------------------------------------------- ecrans
PAGE = """
<!doctype html><html lang="fr"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>BatiMat</title>
<style>
 body{font-family:Arial,sans-serif;margin:20px;color:#222}
 nav a{margin-right:14px;font-weight:bold;color:#1f3f7a}
 table{border-collapse:collapse;width:100%;margin-top:14px}
 th,td{border:1px solid #ccc;padding:6px 8px;text-align:left}
 th{background:#1f3f7a;color:#fff} input,select{padding:6px;margin:2px}
</style>
<nav><a href="/clients">Clients</a><a href="/catalogue">Catalogue</a>
<a href="/documents">Documents</a></nav><hr>
{{ body|safe }}
</html>
"""


def page(body):
    return render_template_string(PAGE, body=body)


@app.route("/")
def accueil():
    return redirect(url_for("clients"))


@app.route("/clients", methods=["GET", "POST"])
def clients():
    if request.method == "POST":
        f = request.form
        query(
            "INSERT INTO client (code_client, type_client, nom_client, niu_client, telephone) "
            "VALUES (%s,%s,%s,%s,%s)",
            (f["code"], f["type"], f["nom"], f["niu"] or None, f["tel"] or None),
            commit=True,
        )
        return redirect(url_for("clients"))
    rows = query("SELECT * FROM client ORDER BY code_client")
    body = render_template_string(
        """
<h2>Clients</h2>
<form method="post">
 <input name="code" placeholder="Code" required>
 <select name="type"><option>PP</option><option>PM</option></select>
 <input name="nom" placeholder="Nom" required>
 <input name="niu" placeholder="NIU">
 <input name="tel" placeholder="Telephone">
 <button>Ajouter</button>
</form>
<table><tr><th>Code</th><th>Type</th><th>Nom</th><th>NIU</th><th>Telephone</th></tr>
{% for c in rows %}<tr><td>{{c.code_client}}</td><td>{{c.type_client}}</td>
<td>{{c.nom_client}}</td><td>{{c.niu_client or ''}}</td><td>{{c.telephone or ''}}</td></tr>{% endfor %}
</table>""",
        rows=rows,
    )
    return page(body)


@app.route("/catalogue")
def catalogue():
    rows = query(
        "SELECT a.designation, f.libelle_famille, u.libelle_unite, a.prix_unitaire "
        "FROM article a JOIN famille f USING (id_famille) JOIN unite u USING (id_unite) "
        "ORDER BY f.libelle_famille, a.designation"
    )
    body = render_template_string(
        """
<h2>Catalogue</h2>
<table><tr><th>Designation</th><th>Famille</th><th>Unite</th><th>Prix unitaire</th></tr>
{% for r in rows %}<tr><td>{{r.designation}}</td><td>{{r.libelle_famille}}</td>
<td>{{r.libelle_unite}}</td><td>{{fcfa(r.prix_unitaire)}}</td></tr>{% endfor %}
</table>""",
        rows=rows,
        fcfa=fcfa,
    )
    return page(body)


@app.route("/documents")
def documents():
    rows = query(
        """
        SELECT d.id_document, COALESCE(d.numero, '(brouillon)') AS numero, d.date_document,
               d.statut, c.nom_client, t.total_ttc,
               CASE WHEN dv.id_document IS NOT NULL THEN 'Devis'
                    WHEN f.id_document  IS NOT NULL THEN 'Facture'
                    WHEN av.id_document IS NOT NULL THEN 'Avoir' END AS type_doc
        FROM document d
        JOIN client c USING (code_client)
        JOIN v_totaux_document t USING (id_document)
        LEFT JOIN devis   dv ON dv.id_document = d.id_document
        LEFT JOIN facture f  ON f.id_document  = d.id_document
        LEFT JOIN avoir   av ON av.id_document = d.id_document
        ORDER BY d.date_document DESC, d.id_document DESC
        """
    )
    body = render_template_string(
        """
<h2>Documents</h2>
<table><tr><th>Numero</th><th>Type</th><th>Date</th><th>Client</th><th>Statut</th>
<th>Total TTC</th><th>PDF</th></tr>
{% for r in rows %}<tr><td>{{r.numero}}</td><td>{{r.type_doc}}</td><td>{{r.date_document}}</td>
<td>{{r.nom_client}}</td><td>{{r.statut}}</td><td>{{fcfa(r.total_ttc)}}</td>
<td><a href="/documents/{{r.id_document}}/pdf">PDF</a></td></tr>{% endfor %}
</table>""",
        rows=rows,
        fcfa=fcfa,
    )
    return page(body)


# -------------------------------------------------------------------- PDF
@app.route("/documents/<int:doc_id>/pdf")
def document_pdf(doc_id):
    doc = query(
        """
        SELECT d.*, t.total_ht, t.remise, t.net_commercial, t.tva, t.total_ttc, tv.taux,
               CASE WHEN dv.id_document IS NOT NULL THEN 'DEVIS'
                    WHEN f.id_document  IS NOT NULL THEN 'FACTURE'
                    WHEN av.id_document IS NOT NULL THEN 'AVOIR' END AS type_doc
        FROM document d
        JOIN v_totaux_document t USING (id_document)
        JOIN taux_tva tv ON tv.id_taux = d.id_taux
        LEFT JOIN devis   dv ON dv.id_document = d.id_document
        LEFT JOIN facture f  ON f.id_document  = d.id_document
        LEFT JOIN avoir   av ON av.id_document = d.id_document
        WHERE d.id_document = %s
        """,
        (doc_id,),
        one=True,
    )
    if not doc:
        abort(404)
    ent = query("SELECT * FROM entreprise WHERE niu_entreprise = %s", (doc["niu_entreprise"],), one=True)
    cli = query("SELECT * FROM client WHERE code_client = %s", (doc["code_client"],), one=True)
    sections = query("SELECT * FROM section WHERE id_document = %s ORDER BY ordre_section", (doc_id,))

    st = getSampleStyleSheet()
    elems = []

    # En-tete entreprise (12 elements lus depuis la table ENTREPRISE)
    if ent["logo"] and os.path.exists(ent["logo"]):
        elems.append(Image(ent["logo"], width=3 * cm, height=2 * cm, hAlign="LEFT"))
    elems.append(Paragraph(f"<b>{ent['raison_sociale']}</b> - {ent['forme_juridique']} "
                           f"au capital de {fcfa(ent['capital'])}", st["Normal"]))
    elems.append(Paragraph(f"{ent['slogan'] or ''}", st["Italic"]))
    elems.append(Paragraph(f"RCCM : {ent['rccm']} - NIU : {ent['niu_entreprise']}", st["Normal"]))
    elems.append(Paragraph(f"{ent['adresse_siege']} - Tel : {ent['telephone']}", st["Normal"]))
    elems.append(Paragraph(f"{ent['email']} - {ent['site_web'] or ''}", st["Normal"]))
    elems.append(Paragraph(f"IBAN : {ent['banque_iban']}", st["Normal"]))
    elems.append(Spacer(1, 0.6 * cm))

    numero = doc["numero"] or "BROUILLON"
    elems.append(Paragraph(f"<b>{doc['type_doc']} N° {numero}</b>", st["Title"]))
    elems.append(Paragraph(f"Date : {doc['date_document']}", st["Normal"]))
    elems.append(Paragraph(f"<b>Client :</b> {cli['nom_client']} ({cli['code_client']})"
                           + (f" - NIU : {cli['niu_client']}" if cli["niu_client"] else ""), st["Normal"]))
    elems.append(Spacer(1, 0.5 * cm))

    # Sections et lignes (le montant de ligne n'est qu'un affichage ; les totaux viennent de la vue)
    data = [["Désignation", "Qté", "Jours", "Pers.", "P.U.", "Montant"]]
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f3f7a")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
    ]
    for s in sections:
        data.append([s["titre_section"], "", "", "", "", ""])
        style.append(("BACKGROUND", (0, len(data) - 1), (-1, len(data) - 1), colors.HexColor("#e6ecf7")))
        lignes = query(
            "SELECT *, ROUND(quantite*COALESCE(nb_jours,1)*COALESCE(nb_personnes,1)*prix_unitaire,0) AS montant "
            "FROM ligne WHERE id_section = %s ORDER BY id_ligne",
            (s["id_section"],),
        )
        for l in lignes:
            data.append([
                l["libelle_ligne"], f"{l['quantite']:g}", l["nb_jours"] or "", l["nb_personnes"] or "",
                fcfa(l["prix_unitaire"]), fcfa(l["montant"]),
            ])
    table = Table(data, colWidths=[7 * cm, 1.5 * cm, 1.3 * cm, 1.3 * cm, 2.6 * cm, 3 * cm], repeatRows=1)
    table.setStyle(TableStyle(style))
    elems.append(table)
    elems.append(Spacer(1, 0.5 * cm))

    tot = [
        ["Total HT", fcfa(doc["total_ht"])],
        [f"Remise ({doc['remise_globale']:g} %)", "- " + fcfa(doc["remise"])],
        ["Net commercial", fcfa(doc["net_commercial"])],
        [f"TVA ({doc['taux']:g} %)" + (" - exonéré" if doc["exoneration"] else ""), fcfa(doc["tva"])],
        ["TOTAL TTC", fcfa(doc["total_ttc"])],
    ]
    t2 = Table(tot, colWidths=[5 * cm, 4 * cm], hAlign="RIGHT")
    t2.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
    ]))
    elems.append(t2)
    elems.append(Spacer(1, 0.5 * cm))

    lettres = num2words(int(doc["total_ttc"]), lang="fr")
    elems.append(Paragraph(f"Arrêté le présent document à la somme de : <b>{lettres} francs CFA</b>.",
                           st["Normal"]))

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm,
                      topMargin=1.5 * cm, bottomMargin=1.5 * cm).build(elems)
    buf.seek(0)
    return send_file(buf, mimetype="application/pdf", download_name=f"{numero}.pdf")


if __name__ == "__main__":
    app.run(debug=True)
