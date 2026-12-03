# Upgrading from 1.0

[← Back to the README](../README.md)

1.0 was in French. Since 1.1, names are in English:

| 1.0 | 1.1 |
|---|---|
| `video_analyser`, `video_infos`, `video_transcrire` | `video_analyze`, `video_info`, `video_transcribe` |
| `comptes` | `accounts` |
| `playlist_enregistrer`, `playlist_supprimer`, `playlist_lire`, `playlist_analyser` | `playlist_save`, `playlist_remove`, `playlist_read`, `playlist_analyze` |
| `--tester`, `--compte`, `--comptes` | `--test`, `--account`, `--accounts` |
| `--ajouter-compte`, `--supprimer-export` | `--add-account`, `--delete-export` |
| `--compte-par-defaut`, `--retirer-compte`, `--telecharger-modele` | `--default-account`, `--remove-account`, `--download-model` |

Your data carries over: a 1.0 `playlists.json` and the `comptes/` folder are still read. Reinstall the skill.
