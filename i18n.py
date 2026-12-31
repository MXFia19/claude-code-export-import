"""
Interface language. English is written in gui.py and doubles as the key here;
fixed labels are translated by walking the widgets (App.translate), messages with
values in them through tr("... {n}").format(n=...).

What the core prints in the log stays in English: it is the command line's output.
"""
import os
import sys

FR = {
    # menu, settings, page texts
    "Claude Code sessions": "Sessions Claude Code",
    "Export sessions": "Exporter des sessions",
    "Import sessions": "Importer des sessions",
    "Migrate everything": "Tout migrer",
    "Settings": "Réglages",
    "Show log": "Afficher le journal",
    "Hide log": "Masquer le journal",
    "Theme": "Thème",
    "Same as the system": "Comme le système",
    "Light": "Clair",
    "Dark": "Sombre",
    "Language": "Langue",
    "Français": "Français",
    "English": "English",
    "Claude's folders": "Dossiers de Claude",
    "How the window looks, and where Claude keeps its data.":
        "L'apparence de la fenêtre et l'emplacement des données de Claude.",
    "Leave them empty unless sessions are missing: they are found automatically. They apply to exports and imports.":
        "Laisse vide sauf s'il manque des sessions : ils sont trouvés automatiquement. Valable pour les exports et les imports.",
    "Default: {path}": "Par défaut : {path}",
    "Refresh the list": "Actualiser la liste",
    "Choose the sessions to move or share. Each one becomes its own .zip.":
        "Choisis les sessions à déplacer ou à partager. Chacune devient un fichier .zip.",
    "Protect with a password": "Protéger par un mot de passe",
    "No session matches.": "Aucune session ne correspond.",
    "No session found. Settings lets you point to Claude's folders.":
        "Aucune session trouvée. Tu peux indiquer les dossiers de Claude dans Réglages.",
    "No sessions found. If Claude is installed somewhere unusual, point to its folders in Settings and refresh the list.\n":
        "Aucune session trouvée. Si Claude est installé à un endroit inhabituel, indique ses dossiers dans Réglages, puis actualise la liste.\n",
    "Add sessions you exported or received as .zip files.": "Ajoute des sessions exportées ou reçues en .zip.",
    "Move all your sessions to another computer. Memories and CLAUDE.md travel too.":
        "Déplace toutes tes sessions vers un autre ordinateur. Les mémoires et CLAUDE.md suivent aussi.",
    "1. On the old computer: export": "1. Ancien ordinateur : exporter",
    "2. On the new computer: restore": "2. Nouvel ordinateur : restaurer",
    "An external drive, for example. If an export was interrupted, choose the same folder to continue it.":
        "Un disque externe, par exemple. Si un export a été interrompu, choisis le même dossier pour le reprendre.",
    "Also bring cloud sessions": "Emporter aussi des sessions cloud",
    "One claude.ai/code link per line; add  | <folder>  to give one its own project folder:":
        "Un lien claude.ai/code par ligne ; ajoute  | <dossier>  pour lui donner son propre dossier :",
    "Password for the zips:": "Mot de passe des zips :",
    "These zips are protected. Password:": "Ces zips sont protégés. Mot de passe :",
    "Wrong password. Try again:": "Mot de passe incorrect. Réessaie :",
    "It didn't complete. The log has the details.": "L'opération n'a pas abouti. Les détails sont dans le journal.",
    # window, shared bar
    "Claude Code — Export / Import sessions": "Claude Code — Exporter / importer des sessions",
    "Cancel": "Annuler",
    "Browse…": "Parcourir…",
    "\n{line}\nWorking…\n": "\n{line}\nEn cours…\n",
    "Cancelling…": "Annulation…",
    "Cancelled": "Annulé",
    "Stopped. What was already finished is kept.": "Arrêté. Ce qui était déjà terminé est conservé.",
    "Something went wrong": "Un problème est survenu",
    "A job is still running": "Une opération est en cours",
    "Quit anyway? The file being written is lost; the finished ones are kept.":
        "Quitter quand même ? Le fichier en cours est perdu, ceux déjà terminés sont conservés.",
    # password
    "Password": "Mot de passe",
    "Type the password again. Without it, nobody can open these zips, not even you.":
        "Retape le mot de passe. Sans lui, personne ne peut ouvrir ces zips, même pas toi.",
    "The two passwords differ.": "Les deux mots de passe sont différents.",
    "Protected zips need one more module. Install it, then try again:\n\n{cmd}":
        "Les zips protégés demandent un module en plus. Installe-le, puis réessaie :\n\n{cmd}",
    # export
    "Search:": "Rechercher :",
    "Show archived": "Afficher les archivées",
    "Session": "Session",
    "Project folder": "Dossier du projet",
    "Last used": "Dernière utilisation",
    "Size": "Taille",
    "Select all": "Tout sélectionner",
    "Clear": "Désélectionner",
    "Refresh": "Actualiser",
    "Export selected…": "Exporter la sélection…",
    "{n} selected ({size})": "{n} sélectionnée(s) ({size})",
    "{n} session(s)": "{n} session(s)",
    " (archived)": " (archivée)",
    "Claude home (your .claude folder):": "Dossier .claude :",
    "Claude app store (claude-code-sessions):": "Dossier claude-code-sessions :",
    "Select your .claude folder": "Choisis ton dossier .claude",
    "Select the claude-code-sessions folder": "Choisis le dossier claude-code-sessions",
    "Could not list sessions: {e}\n": "Impossible de lister les sessions : {e}\n",
    "Choose another folder": "Choisis un autre dossier",
    "This folder belongs to Claude's own data:\n{path}\n\nSave the export somewhere else.":
        "Ce dossier contient les données de Claude :\n{path}\n\nEnregistre l'export ailleurs.",
    "It may not fit": "Place peut-être insuffisante",
    "The sessions take {need} before compression, and this drive has {free} free.\n\n"
    "A folder on another drive is safer. Continue anyway?":
        "Les sessions pèsent {need} avant compression, et ce disque a {free} libres.\n\n"
        "Un dossier sur un autre disque est plus sûr. Continuer quand même ?",
    "Pick a session": "Choisis une session",
    "Select one or more sessions first (or Select all).":
        "Sélectionne d'abord une ou plusieurs sessions (ou Tout sélectionner).",
    "Save session bundle": "Enregistrer la session",
    "Zip bundle": "Fichier zip",
    "All files": "Tous les fichiers",
    "Exported": "Export terminé",
    "Saved:\n{path}\n\nUse the Import tab on the other machine.":
        "Enregistré :\n{path}\n\nUtilise l'onglet Importer sur l'autre ordinateur.",
    "Folder to save the .zip files": "Dossier où enregistrer les .zip",
    "{n} session(s) are now in:\n{path}": "{n} session(s) enregistrée(s) dans :\n{path}",
    # backup, import list, web pages
    "Backup": "Sauvegarde",
    "Save as a web page…": "Page web…",
    "Save as a web page": "Enregistrer en page web",
    "Folder to save the web pages": "Dossier où enregistrer les pages web",
    "You": "Toi",
    "Summary of the earlier conversation": "Résumé de la conversation précédente",
    "Saved": "Enregistré",
    "The conversation can now be read in any browser:\n{path}":
        "La conversation se lit maintenant dans n'importe quel navigateur :\n{path}",
    "Skip the sessions already on this computer": "Ignorer les sessions déjà sur cet ordinateur",
    "Add .zip files…": "Ajouter des .zip…",
    "Remove from the list": "Retirer de la liste",
    "Date": "Date",
    "Add the .zip files to see what they hold.":
        "Ajoute des fichiers .zip pour voir ce qu'ils contiennent.",
    "Keep a copy of your sessions on another drive. Only what changed is written again.":
        "Garde une copie de tes sessions sur un autre disque. Seul ce qui a changé est réécrit.",
    "Update the backup": "Mettre à jour la sauvegarde",
    "Backup folder:": "Dossier de sauvegarde :",
    "Backup folder": "Dossier de sauvegarde",
    "Free up space…": "Libérer de la place…",
    "Free up space": "Libérer de la place",
    "Bring back…": "Remettre ici…",
    "Bring back": "Remettre ici",
    "No session found.": "Aucune session trouvée.",
    "Looking…": "Vérification…",
    "Not saved yet": "Pas encore sauvegardée",
    "Changed since": "Modifiée depuis",
    "Up to date": "À jour",
    "Only in the backup": "Seulement sauvegardée",
    "{n} of {total} up to date": "{n} sur {total} à jour",
    "{n} session(s) to save": "{n} session(s) à sauvegarder",
    "Everything is saved": "Tout est sauvegardé",
    "Choose the backup folder first, on another drive for example.":
        "Choisis d'abord le dossier de sauvegarde, par exemple sur un autre disque.",
    "The backup is up to date:\n{path}": "La sauvegarde est à jour :\n{path}",
    "Claude is open": "Claude est ouvert",
    "Quit it first (menu → Quit), or the sessions may not show up.\n\nContinue anyway?":
        "Quitte-le d'abord (menu → Quitter), sinon les sessions risquent de ne pas apparaître.\n\nContinuer quand même ?",
    "Quit Claude first (menu → Quit), the terminal ones too, then try again.":
        "Quitte d'abord Claude (menu → Quitter), y compris dans les terminaux, puis réessaie.",
    "Select sessions that are \"Up to date\" in the backup. The others have to be saved first.":
        "Sélectionne des sessions « À jour » dans la sauvegarde. Les autres doivent d'abord être sauvegardées.",
    "Delete {n} session(s) from this computer, {size}?\n\n{names}\n\nEach one is first compared with its copy in the backup. After that the backup is the ONLY copy: keep that folder. \"Bring back\" puts them here again.":
        "Supprimer {n} session(s) de cet ordinateur, soit {size} ?\n\n{names}\n\nChacune est d'abord comparée à sa copie dans la sauvegarde. Ensuite, la sauvegarde sera la SEULE copie : garde bien ce dossier. « Remettre ici » permet de les faire revenir.",
    "{n} session(s) are now only in the backup:\n{path}":
        "{n} session(s) sont maintenant seulement dans la sauvegarde :\n{path}",
    "Select sessions that are \"Only in the backup\".":
        "Sélectionne des sessions « Seulement sauvegardée ».",
    "No session in: {names}": "Aucune session dans : {names}",
    " (protected)": " (protégé)",
    "{n} session(s) were already on this computer, and skipped.":
        "{n} session(s) étaient déjà sur cet ordinateur et ont été ignorées.",
    "Read": "Lire",
    "↻": "↻",
    "Automatic:": "Automatique :",
    "Never": "Jamais",
    "Every day": "Chaque jour",
    "Every week": "Chaque semaine",
    "In the conversations": "Dans les conversations",
    "Find the copies…": "Trouver les copies…",
    "Find the copies": "Trouver les copies",
    "Search": "Recherche",
    "Claude Code conversations": "Conversations Claude Code",
    "Nobody said that in these sessions.": "Personne n'a dit ça dans ces sessions.",
    "No session is entirely contained in another.":
        "Aucune session n'est entièrement contenue dans une autre.",
    "{n} session(s), {size}, are entirely contained in another one. They are now selected:\n\n{names}\n\nNothing was deleted. \"Free up space…\" removes them from this computer if you want; their backup stays.":
        "{n} session(s), soit {size}, sont entièrement contenues dans une autre. Elles sont maintenant sélectionnées :\n\n{names}\n\nRien n'a été supprimé. « Libérer de la place… » les retire de cet ordinateur si tu veux ; leur sauvegarde reste.",
    "This backup has a password, and nobody would be there to type it. Use another folder for the automatic backup.":
        "Cette sauvegarde a un mot de passe, et personne ne serait là pour le taper. Utilise un autre dossier pour la sauvegarde automatique.",
    "Automatic backup": "Sauvegarde automatique",
    "Set. Every day at 19:00, or every Sunday, or as soon as the computer is on after that. If the drive is not connected, it waits for the next time.\n\nKeep this program where it is:\n{path}":
        "C'est réglé : chaque jour ou chaque dimanche à 19 h, ou dès que l'ordinateur est allumé ensuite. Si le disque n'est pas branché, ce sera pour la fois suivante.\n\nLaisse ce programme à sa place :\n{path}",
    "done": "faite",
    "folder not found": "dossier introuvable",
    "password needed": "mot de passe nécessaire",
    "failed": "échec",
    "  (copy)": "  (copie)",
    # cloud
    "  (Remote Control: not in the cloud)": "  (Remote Control : pas dans le cloud)",
    "Not in the cloud, because they ran on a computer (Remote Control):\n{names}\n\nExport them from that computer, on the \"Export sessions\" page.":
        "Pas dans le cloud, car elles ont tourné sur un ordinateur (Remote Control) :\n{names}\n\nExporte-les depuis cet ordinateur, page « Exporter des sessions ».",
    "This folder is not a git repository:\n{path}\n\nChoose the folder that holds the code of the session you want. The sessions already in the list do not need this: select them and use \"Export cloud session…\".":
        "Ce dossier n'est pas un dépôt Git :\n{path}\n\nChoisis le dossier qui contient le code de la session voulue. Les sessions déjà dans la liste n'en ont pas besoin : sélectionne-les et utilise le bouton d'export.",
    "This folder has changes that are not committed:\n{path}\n\nCommit or stash them first: Claude Code may switch branch.":
        "Ce dossier contient des modifications non committées :\n{path}\n\nCommitte-les ou mets-les de côté d'abord : Claude Code peut changer de branche.",
    "Or paste a link, or open a saved claude.ai/code page:":
        "Ou colle un lien, ou ouvre une page claude.ai/code enregistrée :",
    "Seen in the Claude app on this computer. For the others: open claude.ai/code in your browser, scroll the list to its end, save the page (Ctrl+S) and open that file below.":
        "Vues dans l'app Claude sur cet ordinateur. Pour les autres : ouvre claude.ai/code dans ton navigateur, fais défiler la liste jusqu'en bas, enregistre la page (Ctrl+S) et ouvre ce fichier ci-dessous.",
    "Saved claude.ai/code page":
        "Page claude.ai/code enregistrée",
    "Web page":
        "Page web",
    "No session found in it. Save the page once the list of sessions is showing.":
        "Aucune session trouvée dedans. Enregistre la page une fois la liste des sessions affichée.",
    "{n} session(s) read, {new} new in the list. Those running on a computer (Remote Control) are left out.":
        "{n} session(s) lue(s), dont {new} nouvelle(s) dans la liste. Celles qui tournent sur un ordinateur (Remote Control) sont ignorées.",
    "Cloud sessions": "Sessions cloud",
    "Export sessions that ran in the cloud (claude.ai/code, or Cloud in the app). Claude Code pulls them down, so it has to be signed in: claude auth login.":
        "Exporte des sessions exécutées dans le cloud (claude.ai/code, ou Cloud dans l'app). Claude Code les télécharge, il doit donc être connecté : claude auth login.",
    "Project folder for them:": "Dossier du projet :",
    "Where the sessions will belong, e.g. your clone of their repository. Nothing in it is changed.":
        "Là où seront rattachées les sessions, ex. ta copie du dépôt. Rien n'y est modifié.",
    "Find the names": "Trouver les noms",
    "(Remote Control: not in the cloud)": "(Remote Control : pas dans le cloud)",
    "There is no other name to look for.": "Il n'y a pas d'autre nom à chercher.",
    "The names are in the list.": "Les noms sont dans la liste.",
    "The app did not keep the title of {n} session(s). Claude Code will download each of them (a few seconds each), and they will be named after their first request.":
        "L'app n'a pas gardé le titre de {n} session(s). Claude Code va télécharger chacune d'elles (quelques secondes par session), et elles prendront le nom de leur première demande.",
    "View in the browser": "Voir en ligne",
    "Choose in Claude Code…": "Choisir dans Claude Code…",
    "Choose in Claude Code": "Choisir dans Claude Code",
    "Repository": "Dépôt",
    "Last opened": "Dernière ouverture",
    "No cloud session seen on this computer.": "Aucune session cloud vue sur cet ordinateur.",
    "Could not look for cloud sessions: {e}\n": "Impossible de chercher les sessions cloud : {e}\n",
    "(untitled)": "(sans titre)",
    "{n} selected": "{n} sélectionnée(s)",
    "Select a session in the list first.": "Sélectionne d'abord une session dans la liste.",
    "Select sessions in the list, or paste a claude.ai/code link.":
        "Sélectionne des sessions dans la liste, ou colle un lien claude.ai/code.",
    "Choose the project folder the sessions should belong to.":
        "Choisis le dossier du projet auquel rattacher les sessions.",
    "Add the detected sessions": "Ajouter les sessions détectées",
    "A terminal opens with Claude Code's own list.\n\n1. Choose the session there.\n2. When it says \"Session resumed\", type /exit.\n\nThe project folder has to be a checkout of the session's repository, with no uncommitted change. It may switch branch meanwhile, and is switched back afterwards.":
        "Un terminal s'ouvre avec la liste de Claude Code.\n\n1. Choisis-y la session.\n2. Quand il affiche « Session resumed », tape /exit.\n\nLe dossier du projet doit être une copie du dépôt de la session, sans modification en cours. Sa branche peut changer pendant ce temps, puis elle est remise.",
    "Export cloud session…": "Exporter la session cloud…",
    "Project folder for the cloud session": "Dossier du projet de la session cloud",
    "Save the session as": "Enregistrer la session sous",
    "Saved {name}.\n\nImport it on the other machine like any other session.":
        "{name} enregistré.\n\nImporte-le sur l'autre ordinateur comme les autres sessions.",
    # import
    "Project folder (optional):": "Dossier du projet (facultatif) :",
    "Leave the folder empty to keep each session's original path.":
        "Laisse le dossier vide pour garder le chemin d'origine de chaque session.",
    "Import": "Importer",
    "Choose session .zip file(s)": "Choisis les fichiers .zip",
    "Project folder on this PC": "Dossier du projet sur ce PC",
    "Choose a .zip": "Choisis un .zip",
    "Pick one or more session .zip files to import first.": "Choisis d'abord un ou plusieurs .zip à importer.",
    "Imported": "Import terminé",
    "Done — {n} session(s) imported.\n\nNow QUIT the Claude app (menu → Quit) and reopen it.\n"
    "They will be in the projects' Recents.":
        "{n} session(s) importée(s).\n\nQUITTE maintenant l'app Claude (menu → Quitter), puis rouvre-la.\n"
        "Elles seront dans les sessions récentes des projets.",
    # migrate
    "Save to folder:": "Dossier :",
    "Also take my settings and MCP servers": "Prendre aussi mes réglages et serveurs MCP",
    "Otherwise the new machine starts with every integration to set up again. These files can hold "
    "passwords and API tokens — the log names each one that does.":
        "Sinon, toutes les intégrations seront à reconfigurer. Ces fichiers peuvent contenir des mots de "
        "passe et des clés API : le journal indique lesquels.",
    "Their project folder:": "Leur dossier de projet :",
    "They live in your account, not on this disk: on a new machine with the same account they are already "
    "there. List them when changing accounts, or to keep them as local sessions. Needs Claude Code signed "
    "in (claude auth login).":
        "Elles sont dans ton compte, pas sur ce disque : avec le même compte, elles sont déjà sur le nouvel "
        "ordinateur. Ajoute-les si tu changes de compte ou pour les garder en local. Claude Code doit être "
        "connecté (claude auth login).",
    "Export everything": "Tout exporter",
    "Bundle folder:": "Dossier exporté :",
    "Reproduce my sidebar (pinned sessions, order, grouping)":
        "Reproduire ma barre latérale (épinglées, ordre, groupes)",
    "Keeps the original session ids, without which every pin points at nothing. Quit the Claude app "
    "before restoring.":
        "Garde les identifiants d'origine, sans lesquels les épingles ne marchent plus. Quitte l'app Claude "
        "avant de restaurer.",
    "Also list sessions that never showed in the old sidebar":
        "Lister aussi les sessions absentes de l'ancienne barre latérale",
    "Off by default, so the new machine shows what the old one showed. Turning this on surfaces sessions "
    "started from the terminal, abandoned branches included.":
        "Désactivé par défaut, pour retrouver la même liste. Activé, il affiche aussi les sessions lancées "
        "depuis le terminal, y compris les branches abandonnées.",
    "Where each folder lives on THIS machine (leave blank to skip that project):":
        "Emplacement de chaque dossier sur CET ordinateur (vide = projet ignoré) :",
    "Pick the bundle folder above to load the paths.": "Choisis le dossier exporté ci-dessus pour charger les chemins.",
    "Suggest destinations": "Proposer des dossiers",
    "Preview (no changes)": "Aperçu (sans rien changer)",
    "Restore everything": "Tout restaurer",
    "Project folder for the cloud sessions": "Dossier de projet des sessions cloud",
    "Folder to save the migration bundle": "Dossier où enregistrer l'export",
    "Folder containing the migration bundle": "Dossier contenant l'export",
    "No path-map.template.json here — is this a folder made by \"Export everything\"?":
        "Pas de path-map.template.json ici : ce dossier vient-il bien de « Tout exporter » ?",
    "Could not read the template: {e}": "Impossible de lire le modèle : {e}",
    "Loaded {n} source paths from the bundle.\n": "{n} chemins chargés depuis l'export.\n",
    "Nothing to suggest": "Rien à proposer",
    "Pick the bundle folder first.": "Choisis d'abord le dossier exporté.",
    "Pick a folder": "Choisis un dossier",
    "Choose where to save the bundle.": "Choisis où enregistrer l'export.",
    "Choose the project folder for the cloud sessions (or add  | <folder>  to each line).":
        "Choisis le dossier de projet des sessions cloud (ou ajoute  | <dossier>  à chaque ligne).",
    "Everything bundled.\n\nCopy this folder to the new machine, then use step 2 there.":
        "Tout est exporté.\n\nCopie ce dossier sur le nouvel ordinateur, puis fais-y l'étape 2.",
    "Choose the bundle folder.": "Choisis le dossier exporté.",
    "No destinations": "Aucune destination",
    "Fill in at least one destination.\n\nTip: \"Suggest destinations\" fills them from your home folder.":
        "Remplis au moins une destination.\n\nConseil : « Proposer des dossiers » les remplit pour toi.",
    "Restore everything?": "Tout restaurer ?",
    "This adds {n} project path(s) to this machine's Claude.\n\nExisting sessions are never deleted or "
    "modified.\n\n":
        "{n} dossier(s) de projet seront ajoutés au Claude de cet ordinateur.\n\nLes sessions existantes ne "
        "sont ni supprimées ni modifiées.\n\n",
    "Quit the Claude app before continuing. Your current sidebar will be replaced by the one from the "
    "bundle (a copy of it is kept next to it, as .before-import).":
        "Quitte l'app Claude avant de continuer. Ta barre latérale actuelle sera remplacée par celle de "
        "l'export (une copie est gardée à côté, en .before-import).",
    "Close the Claude app first — it rewrites its index when it quits.":
        "Ferme d'abord l'app Claude : elle réécrit son index en quittant.",
    "Could not save the map": "Impossible d'enregistrer les chemins",
    "Preview": "Aperçu",
    "Restored": "Restauration terminée",
    "Nothing was written — this is what would happen.": "Rien n'a été écrit : voici ce qui se passerait.",
    "Done.\n\nQuit and reopen Claude to see the sessions.":
        "Terminé.\n\nQuitte puis rouvre Claude pour voir les sessions.",
}


def detect():
    """'fr' on a French system, else 'en'. CCEI_LANG=fr|en decides instead."""
    forced = os.environ.get('CCEI_LANG', '').lower()
    if forced:
        return 'fr' if forced.startswith('fr') else 'en'
    if sys.platform == 'win32':
        try:
            import ctypes
            return 'fr' if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x0C else 'en'
        except Exception:
            return 'en'
    lang = os.environ.get('LC_ALL') or os.environ.get('LC_MESSAGES') or os.environ.get('LANG') or ''
    return 'fr' if lang.lower().startswith('fr') else 'en'


lang = detect()


def tr(text):
    return FR.get(text, text) if lang == 'fr' else text
