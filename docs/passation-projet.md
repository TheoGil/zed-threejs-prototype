# Passation du projet — prototype ZED + three.js

Vue d'ensemble du prototype `zed-threejs-prototype` (octobre à décembre 2026), écrite le 2026-12-11 pour les sessions
Claude qui implémenteront le produit final dans un autre projet, déjà existant.

## À lire d'abord : ce prototype inspire, il ne prescrit pas

Le produit final s'appuiera en partie sur ce que ce prototype a trouvé, et sur ce qu'il a raté. **Ce n'est pas un plan à
recopier.** Concrètement :

- **Reprendre les constats, pas l'architecture.** Ce qui a de la valeur ici : les mesures, les échecs et leurs raisons,
  les formules vérifiées, les pièges. Le découpage en fichiers, le bridge Python, le protocole WebSocket et les panneaux
  Tweakpane sont des choix de prototypage (voir « Raccourcis du prototype »).
- **Le projet cible prime.** Ses conventions, son stack, sa boucle de rendu, son système de réglages et de persistance
  passent avant les façons de faire d'ici. Ce document ne connaît pas le stack du projet cible.
- **Avant de porter une brique, deux questions :** le besoin existe-t-il dans le produit ? Le constat qui la justifiait
  tient-il encore (autre caméra, autre scène, autre moteur) ?
- **Les valeurs par défaut ne sont pas des vérités.** Bias, marges, σ, seuils de confiance ont été réglés à l'œil sur
  quelques enregistrements. Elles donnent un ordre de grandeur, à refixer sur place.
- **Respecter les degrés de confiance** de la section « Ce qu'on sait ». Un point « non validé » est une hypothèse.

### Les sources, de la plus générale à la plus détaillée

| Source | Contenu |
| --- | --- |
| Ce document | Vue d'ensemble, degrés de confiance, raccourcis à ne pas reproduire, questions ouvertes |
| `docs/passation-occlusion-profondeur.md` | Bridge, protocole, pipeline d'occlusion, expériences de bords (SDF, gaussienne, bilatéral), calibration, pièges three.js |
| `docs/passation-portrait-zoom-recadrage.md` | Mode portrait (formules de rotation), zoom et recadrage (projection sur une fenêtre) |
| `README.md` | Référence de chaque réglage, installation, specs matérielles, idées mises de côté (en anglais) |
| Le code, via git | Voir « Où trouver quoi » ; tout est sur GitHub, sauf un ancien stash sans intérêt connu |

Ce document ne répète pas les deux passations : il renvoie vers elles pour le détail.

## Le besoin, tel qu'on le connaît

- Une **ZED 2i fixe** filme une scène d'environ 5 × 5 m. Le rendu montre la vidéo, avec du **contenu 3D virtuel
  incrusté et caché là où le monde réel est devant lui** (occlusion par la profondeur).
- Sur scène : des **personnes** et des **« corps de test »** (pavés droits qui représentent un volume ou une personne).
  Les deux doivent occulter le virtuel.
- Contenu virtuel essayé : plans posés au sol, grille de sphères animées, **capteur laser de porte** (boîtier + rideau de
  lasers coupé par les passants). Besoin exprimé : composer un **nuage de points 3D dont l'origine est un objet
  physique** (le capteur réel), ce qui demande une calibration extrinsèque.
- Usage en événement (le README parle de faire tourner l'expérience « une journée entière »).
- Possiblement caméra en **portrait**, et rendu recadré (16:9, 9:16, 3:2, 2:3) et zoomé.
- **Inconnus :** le stack du projet cible, le format et le transport des données du capteur réel, le besoin de
  transparence dans le contenu virtuel, la machine finale.

## Chronologie

| Dates | Session | Travail |
| --- | --- | --- |
| 2026-10-04 → 10-09 | Occlusion (1re session) | Prototype complet sur `main` : bridge, pipeline d'occlusion en 3 étapes, plans, détection, capteur factice, sphères. Plusieurs étapes ajoutées puis retirées. |
| 2026-10-09 → 10-12 | Occlusion (1re session) | Branche `depth-occlusion` : l'utilisateur repart d'une app minimale pour comprendre chaque étape ; expériences de bords (SDF, lissage gaussien, filtre bilatéral). |
| 2026-11-13 (commité le 12-11) | Portrait / zoom (2e session) | Mode portrait, correctif de gel vidéo, zoom et recadrage (`bca8af9`). |
| En parallèle | Hors de ces sessions | Prototype Unity (`C:\Users\theog\dev\zed-unity-prototype`), voir plus bas. |

Le prototype a été écrit pour comprendre et comparer, pas pour durer. Le problème central, **la qualité des bords
d'occlusion, reste ouvert.**

## Ce qu'on sait, par degré de confiance

### Établi : mesuré, vérifié numériquement, ou observé sans ambiguïté

| Constat | Détail |
| --- | --- |
| La depth ZED est la distance **le long de Z**, pas la distance euclidienne | Elle se compare directement à la `viewZ` linéarisée d'un moteur 3D. |
| Repère : caméra gauche, mètres, `RIGHT_HANDED_Y_UP`, regard vers −Z | Le même que three.js. Unity est main gauche : à convertir. |
| La projection doit venir des **intrinsèques** (fx, fy, cx, cy) | Une `fov` seule ne cale pas le virtuel sur la vidéo (cx, cy décentrés). |
| Changer la résolution caméra **change le champ de vue** | HD2K et HD1080 recadrent le capteur, HD720 et VGA le regroupent (binning). Relire les intrinsèques à chaque ouverture. |
| La stéréo **élargit et bruite** les bords des objets proches | L'information n'est pas dans la depth : l'agrandir ne corrige rien. |
| Les bords en escalier ont **deux causes distinctes** | Les marches des pixels de depth (≈ 3 px écran par pixel de depth à 640×360), et le bruit de valeur, qui fait onduler les intersections presque tangentes. Elles se traitent différemment. |
| La ligne 0 d'un champ de distance exact **est** l'escalier | Un SDF exact seul ne lisse rien : c'est le lissage qui fait le travail. |
| Le **fill** du ZED SDK vaut mieux qu'un bouchage de trous maison | Bouchage maison retiré. |
| Sans test du sol, le bruit du sol **mange** le contenu posé dessus | L'utilisateur a rétabli ce test après l'avoir retiré. |
| Le ZED SDK ne connaît **que le paysage** | `camera_image_flip` tourne de 180°, pas de 90°. La depth reste juste caméra tournée. |
| RVM (matting) rate les personnes de moins de ~100 px et ne couvre pas les objets | Les corps de test (pavés) ne sont pas des personnes. |
| `find_floor_plane` du SDK trouve le sol | Sur l'enregistrement « runners » : à ~2° et ~8 cm d'un plan posé à la main. |
| Formules du portrait et de la fenêtre de zoom | Vérifiées par tests numériques (écart max 1e-16), pas en navigateur. |
| Coûts mesurés (RTX 3060 laptop) | Depth NEURAL ≈ 24 ms, RVM 640×360 ≈ 12 ms, détection multi-class fast ≈ 10 ms (+15 ms avec masques). Passes navigateur : coût non mesurable. |
| Premier lancement d'un modèle IA | Plusieurs minutes par mode NEURAL ; **33 min** estimées pour le modèle de détection « heads fast ». À préchauffer avant l'événement. |
| Matériel USB | Port USB 3 natif requis. Câble USB-A → USB-C : OK. USB-C → USB-C : erreur à l'ouverture. |
| ChArUco : taille minimale des marqueurs | ~25–30 px par côté ; des marqueurs de 11 mm ne se lisent qu'à moins de ~40 cm. Pose validée sur image synthétique (0,3 mm, RMS 0,36 px). |

### Prometteur : bon retour de l'utilisateur, pas abouti

- **Bords par réponses binaires lissées par une gaussienne, puis coupe dure, avec érosion**, le seuil étant la
  profondeur du fragment virtuel lui-même. Retour : « vraiment super ». Bords lisses *et* nets ; marche pour personnes,
  objets et intersections. Coûts : coins arrondis, détails fins (< σ) perdus, jusqu'à (2·reach + 2)² lectures par
  fragment. Reste du bruit aux intersections rasantes. Détail : passation occlusion, « Bords SDF et lissage gaussien ».
- **Compositing en une seule passe** (scène virtuelle rendue avec sa depth, comparée à la depth ZED dans le shader du
  fond vidéo) : un seul endroit pour le test, indépendant des matériaux, mais pas de transparence.
- **Matte RVM** pour les personnes : bords doux (cheveux, mains), mais complément seulement, et sous GPL-3.0.

### Essayé, retiré ou sans gain suffisant

« Sans gain » veut dire : sur ces enregistrements, jugé à l'œil, le gain ne justifiait pas la complexité. Ce n'est pas
une preuve d'inutilité dans un autre contexte.

| Essai | Résultat | Où le retrouver |
| --- | --- | --- |
| Fond vide capturé (médiane de depth et couleur), utilisé là où rien n'est devant | Moins de scintillement et de halos, rendu final à peine meilleur. **À reconsidérer** pour une installation fixe et longue. | `f787fb8` (`Background.ts`, `Capture` dans `bridge.py`) |
| Filtre temporel de la depth + accrochage des bords aux contours couleur | Gain insuffisant | `47169b9` (`DepthFilter.ts`) |
| Bouchage des trous côté page | Remplacé par le fill du SDK | `0fb81bb` (`Occluder.ts`) |
| Murs comme occulteurs invisibles (plans statiques à la place de la depth) | « Pas de bénéfice visuel fort » ; **ne pas reproposer en premier** | Non commité |
| Mélange bilinéaire des réponses sur 4 px | « Mieux mais pas net », flou « pâteux » | Historique de `Occlusion.ts` |
| Mélange B-spline sur 16 texels, coupe à 0,5 (état de `main`) | Toujours en escalier | `main`, `Occlusion.ts` |
| Depth à 1280×720 seule | Marches deux fois plus petites, bords « toujours assez mauvais » | Réglage de `main` |
| SDF exact sans lissage | Rien ne change (voir « Établi ») | `depth-occlusion` |
| SDF par jump flooding avec un seuil de profondeur fixe | Seuil unique au lieu de la profondeur du fragment : remplacé | Branche `depth-occlusion-sdf-jfa` |

### Jamais testé ou non validé

- Lissage temporel du résultat ou de la depth (autre que l'essai retiré).
- Suréchantillonnage de la depth guidé par la couleur (joint bilateral upsampling, guided filter).
- NEURAL_PLUS évalué spécifiquement pour les bords.
- Filtre bilatéral de la depth : écrit sur `depth-occlusion`, aucun retour consigné.
- Corps de test (pavés) : aucun enregistrement n'en contient.
- Capteur laser réel, et calibration sur la vraie mire dans la vraie scène.
- Portrait, zoom et recadrage en navigateur ; correctif du gel vidéo.
- Détection automatique de l'orientation par l'IMU ; zoom avec déplacement (pan).
- Le prototype Unity : ce dépôt ne consigne pas ses résultats.

## Invariants valables quel que soit le stack

1. Tout en mètres dans le repère de la caméra gauche. Toute donnée externe (capteur, nuage de points) y est ramenée par
   une calibration.
2. Projection construite depuis les intrinsèques, reconstruite **à chaque changement** de source, résolution ou
   orientation.
3. Comparer la depth ZED à la profondeur virtuelle **linéarisée** (`viewZ`), jamais à la valeur brute du depth buffer
   (non linéaire : un objet à 3 m vaut ≈ 0,98 avec near 0,05 / far 50).
4. Le test d'occlusion se fait avec un **bias** (le prototype : 0,05 à 0,3 m selon la version) et un traitement du sol.
5. Ordre des lignes : la depth arrive ligne du haut en premier ; une texture GPU attend souvent le bas en premier.
6. Toute texture alimentée par un flux de taille variable doit être **réallouée** quand la taille change (en WebGL2,
   three.js alloue un stockage immuable : la copie échoue sans erreur).
7. Portrait : redresser **avant** tout traitement IA sur l'image (RVM détecte mal les personnes couchées). Formules dans
   la passation portrait.
8. Zoom et recadrage : déplacer la **fenêtre dans la projection** et passer une transformation écran → image aux shaders,
   plutôt qu'agrandir le canvas (jusqu'à 16× plus de pixels à zoom 4).
9. Espaces colorimétriques (three.js) : une texture sRGB est décodée en linéaire ; un `ShaderMaterial` doit finir par
   `#include <colorspace_fragment>`.

## Raccourcis du prototype, à ne pas reproduire sans raison

| Raccourci | Pourquoi il était là | Question pour le produit |
| --- | --- | --- |
| **Bridge Python + WebSocket** (JPEG couleur, depth uint16 en mm, boucle mono-thread) | Le ZED SDK ne tourne pas dans un navigateur ; Python itère vite | Le projet cible peut-il appeler le SDK directement (C++, C#, plugin Unity) ? Sinon : encodage, latence, synchronisation couleur/depth, threads. |
| **Persistance par copier-coller** de la console vers des JSON (`default-planes.json`, `sensors.json`, `timestamps.json`) | Pas de backend | Il faut un vrai stockage de la calibration **par installation**. |
| Données **rangées par nom d'enregistrement** | On travaillait sur des SVO | En live, **aucun plan n'existe** (pas d'entrée « Live camera »). Le produit est live d'abord. |
| Orientation **globale**, dans les réglages de depth, perdue au redémarrage | Rapide à brancher | Une orientation par caméra, persistée ; éventuellement par l'IMU. |
| Panneau **Tweakpane** pour tout, vues de debug | Explorer et comparer | Séparer outils de réglage (installateur) et rendu public. |
| Test injecté dans chaque matériau via `onBeforeCompile` (`main`) | Marche sur tous les matériaux three.js, lignes et points compris | Spécifique à three.js et fragile entre versions. Choisir entre ça et une passe de compositing selon le besoin de transparence. |
| **RVM** sur ONNX Runtime **DirectML** | Seul matting rapide trouvé | Licence **GPL-3.0** à valider ; Windows uniquement. |
| Capteur factice, sphères, plans de test | Contenu pour juger l'occlusion | Contenu de test, pas de production. |
| Plans EPIC **codés en dur** dans l'app minimale (`depth-occlusion`) | Aller vite | Faux sur toute autre scène. |
| `DEFAULT_SCENE` pointe vers un fichier absent | Oubli | Sans objet hors prototype. |
| Aucun test automatisé | Vérifications visuelles par l'utilisateur ; scripts numériques jetables | Garder au moins les tests numériques (rotation, fenêtre, projection). |

## L'occlusion : où on en est

C'est le cœur du produit et le problème non résolu. Résumé du chemin :

1. `main` : trois étapes (personnes par RVM, sol, test avec mélange B-spline des réponses). Bords encore en escalier.
2. Essais retirés : fond capturé, filtre temporel, bouchage de trous, murs comme occulteurs.
3. `depth-occlusion` : retour à une app minimale, compositing en une passe, puis bords lissés par gaussienne. Meilleur
   résultat obtenu.

**Deux architectures du test**, toutes deux essayées :

| | Test dans chaque matériau (`main`) | Passe de compositing unique (`depth-occlusion`) |
| --- | --- | --- |
| Transparence | Oui (fondu par l'opacité) | Non : une seule profondeur virtuelle par pixel |
| Lignes, points | Oui | Oui, s'ils écrivent la depth |
| Où vit le test | Dans tous les shaders | Un seul shader |
| Couplage au moteur | Fort (injection de code) | Faible (render target + depth texture) |

**Hypothèse de départ raisonnable**, à confirmer dans le projet cible :

- un test « réponses binaires lissées par une gaussienne, coupe dure, érosion », seuil = profondeur du fragment virtuel ;
- un test du sol (marge ~0,15 m) ;
- un filtre de la depth qui préserve les bords avant le test, contre le bruit aux intersections rasantes ;
- le matte des personnes en option.

**Prochaines pistes, non testées :** lissage temporel, suréchantillonnage guidé par la couleur, NEURAL_PLUS.

**Méthode qui a servi :** chaque étape activable seule et dotée d'une vue de debug, pour juger ce qu'elle apporte. C'est
ainsi que plusieurs étapes ont été retirées faute de gain.

**Prototype Unity** (`C:\Users\theog\dev\zed-unity-prototype`, pas un dépôt git) : un script d'éditeur
(`Assets/ZEDPrototype/Editor/StreetSceneBuilder.cs`) construit une scène avec le rig ZED mono du plugin Unity (URP),
lisant l'enregistrement Street et les plans de `default-planes.json`. Le matériau URP du plugin écrit la depth ZED dans
le depth buffer, ce qui donne l'occlusion native du plugin. Utile comme point de comparaison si le projet cible est sous
Unity ; ses résultats ne sont pas consignés.

## Les autres briques : ce qu'il faut en retenir

| Brique | À retenir |
| --- | --- |
| Pose de plans en 4 clics | Chaque clic est relevé en 3D par la **médiane** de la depth autour du pixel ; rectangle ajusté aux 4 points. Simple et suffisant pour calibrer à la main. |
| Détection du sol | `find_floor_plane` du SDK, rectangle ajusté autour ; devient le plan « ground » du test du sol. |
| Détection d'objets ZED | Hors occlusion. Masques grossiers (en blocs, coupés à la boîte 2D). Les identifiants changent au seek et au bouclage. Voit l'image couchée en portrait. |
| Capteur laser factice | Boîtier + rideau de lasers soumis au test d'occlusion : un passant coupe les lasers. Placement par gizmo ou valeurs exactes. |
| Sphères | Un seul mesh instancié pour une grille : un seul draw. |
| Portrait | Tout tourné dans le bridge : images, intrinsèques, données 3D et 2D du SDK. La page n'a rien de spécifique. |
| Zoom, recadrage | Fenêtre dans l'image, projection sur cette fenêtre, uniform écran → image pour tout shader qui lit vidéo, depth ou matte. |
| Calibration extrinsèque | Recommandée : grand marqueur ArUco ou ChArUco fixé à l'objet, `solvePnP` (IPPE), pose stockée par installation, gizmo pour l'ajustement fin. Le code ChArUco a été jeté ; ses paramètres sont dans la passation occlusion. |

## Questions à poser à l'utilisateur avant de concevoir

1. Quel est le stack du projet cible (web / three.js, Unity, autre) ? Il décide si le SDK est appelé directement et si
   l'occlusion native d'un plugin est une option.
2. Le contenu virtuel final a-t-il besoin de transparence ? Cela choisit l'architecture du test.
3. Live seulement, ou aussi des enregistrements ? Quelle orientation et quel format d'image à l'événement ?
4. Le capteur réel : format, transport, fréquence, et le nuage de points à composer.
5. Comment se fait la calibration sur place, par qui, et où est-elle stockée ?
6. La licence GPL-3.0 de RVM est-elle acceptable ? Le matting est-il seulement nécessaire ?
7. Quelle machine à l'événement ? Le README recommande au moins RTX 4070 Ti, 32 Go, port USB 3 natif, Windows 11.

## Travailler avec l'utilisateur (observé sur ce projet)

- Conversation en français ; code, commentaires et README du prototype en anglais.
- **Yarn** (Classic 1.22), jamais npm ni `package-lock.json`.
- L'utilisateur **teste lui-même dans le navigateur**. Pas de tests de bout en bout ni de captures headless sauf
  demande : vérifications statiques seulement (typecheck, build, compilation Python). Finir chaque compte rendu par ce
  qu'il doit vérifier.
- Il veut **comprendre chaque étape** : il a reconstruit une app minimale pour cela, et il modifie le code lui-même en
  posant des questions. Avancer par petites étapes observables.
- Il juge **à l'œil**, et retire ce dont le gain ne justifie pas la complexité.
- « Mettre de côté » (park) = annuler, consigner dans le README (« Parked ideas ») avec le commit qui contient le code, y
  revenir plus tard.
- Après une modification d'un script serveur (le bridge ici), il faut le relancer : le rechargement de la page ne suffit
  pas.

## Où trouver quoi

Dépôt : `C:\Users\theog\dev\zed-threejs-prototype`, remote `git@github.com:TheoGil/zed-threejs-prototype.git`.

Branches sur GitHub : `main`, `depth-occlusion` et `depth-occlusion-sdf-jfa`. Les deux dernières partent du même
commit, `7c855bc` (« strip back to barebone setup ») : ce sont deux expériences sœurs, pas une suite. Le seul stash
restant (`stash@{0}`, « WIP on main: 2ee3821 ») est un ancien réglage d'occlusion sans intérêt connu, resté en local.

| Quoi | Où | Pour le lire |
| --- | --- | --- |
| Prototype complet | `main` (`bca8af9`) | `README.md`, `web/src/`, `bridge.py` |
| App minimale, bords gaussiens, filtre bilatéral | branche `depth-occlusion` (`ac97b8d`) | `git show depth-occlusion:web/src/fragment.glsl` (aussi `App.ts`, `depthFilter.glsl`) |
| SDF par jump flooding | branche `depth-occlusion-sdf-jfa` (`d820b67`, ancien stash « SDF ») | `git show depth-occlusion-sdf-jfa:web/src/DepthSdf.ts` ; `git diff 7c855bc depth-occlusion-sdf-jfa` |
| Étape « fond capturé » | `f787fb8` | `git show f787fb8:web/src/Background.ts` ; `Capture` dans `git show f787fb8:bridge.py` |
| Filtre temporel, accrochage aux contours | `47169b9` | `git show 47169b9:web/src/DepthFilter.ts` |
| Bouchage de trous | `0fb81bb` | `git show 0fb81bb:web/src/Occluder.ts` |
| Test d'occlusion de `main` | `web/src/Occlusion.ts`, `Occluder.ts`, `Ground.ts` | |
| Portrait | classe `Orientation` dans `bridge.py` | |
| Zoom, recadrage | `web/src/Framing.ts`, `ZedCamera.ts` | |
| Plans, capteur, timestamps par enregistrement | `web/public/*.json` | |
| Fonds capturés | `backgrounds/` (non suivi) | |
| Modèle RVM | `models/rvm_mobilenetv3_fp32.onnx` (non suivi) | |
| Prototype Unity | `C:\Users\theog\dev\zed-unity-prototype` | `Assets/ZEDPrototype/Editor/StreetSceneBuilder.cs` |

**Enregistrements** (racine du dépôt, non suivis par git) :

| Fichier | Contenu connu |
| --- | --- |
| `EPIC_1.svo2`, `EPIC_2.svo2`, `EPIC_3.svo2` | Du 2026-10-09 ; 2 plans au sol chacun dans `default-planes.json` (≈ 3,1 × 3,4 m et 4,6 × 3,0 m, à 3,3–3,7 m). Les plus utilisés pour les expériences de bords. |
| `ZED2_HD1080_Street_H264.svo` | Rue, 30 fps ; utilisé par le prototype Unity |
| `ZED2_HD2K_Runners_H264.svo` | Coureurs, 15 fps ; sert de référence pour la détection du sol |

Aucun enregistrement ne contient de corps de test ni le capteur réel.
