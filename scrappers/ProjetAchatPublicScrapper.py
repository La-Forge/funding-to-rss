from datetime import UTC

import dateparser
import requests

from scrappers.APIScrapper import APIScrapper

FEED_PATH = "feeds/projetachat_feed.xml"


class ProjetsAchatScrapper(APIScrapper):
    """
    Scrapper pour l'API 'Projets d'achats publics' (APProch).
    Source: https://data.economie.gouv.fr/explore/dataset/projets-dachats-publics/
    """

    def __init__(self):
        super().__init__(
            base_url="https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/projets-dachats-publics/records",
            host="data.economie.gouv.fr",
            feed_title="Projets d’achats publics – APProch",
            feed_author="Ministère de l’Économie, des Finances et de l’Industrie",
            feed_link="https://data.economie.gouv.fr/explore/dataset/projets-dachats-publics/",
        )
        self.limit_per_request = 100
        self._siren_cache = {}
        self.expected_count = None

    def get_entity_name_from_siren(self, siren):
        """
        Retourne le nom de l'entité (dénomination) à partir d'un SIREN
        via l'API Recherche d'entreprises (social.gouv).
        Docs: https://www.data.gouv.fr/dataservices/api-recherche-dentreprises/
        """
        if not siren:
            return None
        s = str(siren).strip()
        # Le SIREN est sur 9 chiffres; si ce n'est pas le cas, on essaie quand
        # même mais on gère prudemment.
        if s in self._siren_cache:
            return self._siren_cache[s]

        url = f"https://api.recherche-entreprises.fabrique.social.gouv.fr/api/v1/entreprise/{s}"
        try:
            resp = requests.get(url, timeout=6)
            if resp.status_code == 200:
                js = resp.json() or {}
                # Champs possibles selon l'API
                name = (
                    js.get("nom_complet")
                    or js.get("label")
                    or js.get("nom_raison_sociale")
                    or js.get("nom")
                )
                self._siren_cache[s] = name
            else:
                self._siren_cache[s] = None
        except requests.RequestException:
            self._siren_cache[s] = None

        return self._siren_cache[s]

    def scrapPages(self, verbose=False):
        """
        Fetch the whole dataset, newest first.

        The paginated ``/records`` endpoint hard-caps ``offset + limit`` at 10 000, and the
        dataset is larger, so the tail (and any newly published rows) would silently be lost.
        The ``/exports/json`` endpoint has no such ceiling.
        """
        export_url = self.base_url.removesuffix("/records") + "/exports/json"
        response = requests.get(
            export_url,
            params={"order_by": "date_previsionnelle_de_publication desc"},
            timeout=120,
        )
        response.raise_for_status()
        all_records = response.json()
        self.expected_count = self.get_total_count()

        if verbose:
            print(f"Total récupéré : {len(all_records)} (attendu : {self.expected_count})")

        return self.format_articles(all_records)

    def get_total_count(self):
        """Dataset size as announced by the API, or None if it cannot be read."""
        try:
            resp = requests.get(self.base_url, params={"limit": 1}, timeout=30)
            resp.raise_for_status()
            return resp.json().get("total_count")
        except (requests.RequestException, ValueError):
            return None

    def format_articles(self, data):
        """
        Formate les données API dans le format attendu
        """
        articles = []

        for rec in data:
            fields = rec.get("fields", rec)
            siren = fields.get("siren_de_l_entite_acheteuse")
            entite_nom = self.get_entity_name_from_siren(siren)

            categorie = fields.get("categorie_d_achat", "Pas de catégorie d achat définie")
            date_pub = fields.get(
                "date_previsionnelle_de_publication",
                "Pas de date prévisionnelle de publication définie",
            )
            montant = fields.get(
                "montant_estime_du_marche",
                "Pas de montant estimé du marché défini",
            )
            duree = fields.get("duree_previsionnelle_du_marche")

            description_parts = [
                f"Description : {fields.get('description', '—')}",
                f"Statut : {fields.get('statut', 'Pas de statut défini')}",
                f"Catégorie d'achat : {categorie}",
                f"Date prévisionnelle de publication : {date_pub}",
                f"Entité acheteuse : {entite_nom or '—'} (SIREN : {siren or '—'})",
                f"Montant estimé du marché : {montant}",
                f"Durée prévisionnelle du marché : {duree} mois"
                if duree
                else (
                    "Durée prévisionnelle du marché : Pas de durée prévisionnelle du marché définie"
                ),
            ]
            description = "\n".join(description_parts)

            code = fields.get("code")
            link = (
                f"https://projets-achats.marches-publics.gouv.fr/project/{code}"
                if code
                else "https://projets-achats.marches-publics.gouv.fr/"
            )

            # Try multiple date fields; APIScrapper/BaseScrapper often skips items without a date
            date_candidates = [
                fields.get("date_previsionnelle_de_publication"),
                fields.get("date_de_publication"),
                fields.get("date_mise_en_ligne"),
                fields.get("date"),
                fields.get("updated_at"),
                fields.get("created_at"),
            ]
            date_value = next((d for d in date_candidates if d), None)

            articles.append(
                {
                    "title": fields.get("libelle", "Pas de titre"),
                    "link": link,
                    "description": description,
                    "date": self.parse_date(date_value),
                    "content_class": None,
                }
            )

        return articles

    @staticmethod
    def parse_date(date_str):
        """
        Convertit une date texte en objet datetime *aware* (UTC) pour Feedgen.
        Si la date n'a pas d'information de fuseau, on force UTC.
        """
        if not date_str:
            return None
        dt = dateparser.parse(str(date_str))
        if not dt:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt
