# data-analyst

Agent analyste de données conversationnel (Agents SDK Mistral), déployé sur Mistral Cloud.

Vous donnez un lien vers un fichier CSV dans votre Google Drive ou votre OneDrive, puis vous posez
vos questions en langage naturel (en français). L'agent télécharge le fichier avec **votre
connexion** (connecteurs `google_drive_mcp` et `sharepoint_mcp`), puis répond uniquement avec des
chiffres calculés par des outils fixes en Python (pandas).

## Outils fixes

| Outil | Rôle |
| --- | --- |
| `load_csv` | Charge le texte CSV téléchargé comme dataset de la session |
| `describe_columns` | Décrit chaque colonne : type, valeurs manquantes, stats numériques ou top valeurs |
| `filter_rows` | Compte les lignes correspondant à des filtres et en montre un aperçu |
| `aggregate_by` | Groupe et agrège (somme, moyenne, médiane, compte, min, max, écart-type, nunique) avec filtres optionnels |

Aucune exécution de code arbitraire sur les données : pas de sandbox, et les instructions de
l'agent interdisent tout calcul qui ne vient pas d'un outil.

## Interaction

- Dans Vibe : ouvrez l'agent déployé depuis son lien Vibe Code Web, collez le lien du CSV, posez
  vos questions. Les questions de suivi se font dans la même conversation : le fichier et le
  contexte sont mémorisés par la session.
- En ligne de commande : `mistral agents chat data-analyst`.

## Développement

```bash
uv run --env-file .env mistral agents chat        # chat local
uv run --env-file .env python main.py             # test programmatique
```

## Déploiement

```bash
git push
mistral agents deploy
```

La session d'un agent déployé est durable : elle survit aux redémarrages et est stockée par
Mistral (durée par défaut : 24 h).
