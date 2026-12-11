# Passation — occlusion par la profondeur (prototype ZED + three.js)

Session ouverte le 2026-10-04 (commit `d0c87d2`, « init »), dernières expériences le 2026-10-12, document écrit le
2026-12-11.

## Contexte

Cette session a construit l'essentiel du prototype `zed-threejs-prototype`. Une ZED 2i fixe filme une scène de 5 × 5 m.
Du contenu 3D virtuel (plans, sphères, un capteur laser de porte) est incrusté dans la vidéo, caché là où le monde réel
est devant lui. Sur scène il y a des personnes et des « corps de test » : des pavés droits qui représentent un volume ou
une personne.

- **Lecteurs :** la session Claude qui fusionnera les passations, et les développeurs qui porteront le prototype dans le
  produit final (un autre projet, déjà existant).
- **Hors périmètre :** le mode portrait, le zoom et le recadrage (commit `bca8af9`). Ils sont décrits dans
  `docs/passation-portrait-zoom-recadrage.md`, la passation de l'autre session.
- **Référence complète du prototype :** le `README.md` (réglages, fichiers, installation, specs matérielles). Ce document
  ne le recopie pas : il donne l'architecture, les décisions, ce qui a échoué et pourquoi, et les pistes ouvertes.

Le problème central de la session, **toujours ouvert**, est la qualité des bords d'occlusion : ils sont en escalier et
bruités. La piste la plus prometteuse (bords par champ de distance + lissage gaussien) est sur la branche
`depth-occlusion`, pas sur `main`.

## Où est le code

| Emplacement | Contenu | État |
| --- | --- | --- |
| `main` jusqu'à `e095ee8` | Le prototype complet : bridge, pipeline d'occlusion en 3 étapes, plans, détection, capteur, sphères | Stable, utilisé |
| `main`, `bca8af9` | Portrait, zoom, recadrage (autre session) | Voir l'autre passation |
| Branche `depth-occlusion` (`7c855bc` → `ac97b8d`) | Page réduite au strict minimum, puis expériences : bords SDF, lissage gaussien, filtre bilatéral | Expérimental ; le bridge n'y est pas modifié |
| Branche `depth-occlusion-sdf-jfa` (`d820b67`, ancien stash « SDF », posé sur `7c855bc`) | Variante SDF par jump flooding (`DepthSdf.ts`) | Expérience mise de côté |
| Stash `stash@{0}` (sur `main`, `2ee3821`), local seulement | Ancien WIP de réglages d'occlusion | Ancien, sans intérêt connu |
| Nulle part | Détection de la mire ChArUco (`Charuco.ts`, `find_charuco` dans `bridge.py`) | Écrite puis jetée par l'utilisateur ; décrite plus bas pour la refaire |

`DEFAULT_SCENE` vaut `"HD720_SN30983530_09-54-01"` dans les deux branches. Ce fichier n'est pas sur le disque, donc le
bridge ouvre la première scène trouvée. Le passage à `EPIC_3` par défaut n'a pas été commité.

## Architecture du prototype (`main`)

```
ZED 2i ou .svo/.svo2 ──► bridge.py (Python, ZED SDK 5.5, RVM sur ONNX/DirectML)
                          │ WebSocket ws://localhost:8765
                          ▼
                         page web/ (TypeScript, three.js, Tweakpane 4, Vite, yarn)
                          vidéo en fond + contenu 3D avec test d'occlusion par pixel
```

### Le bridge

- Lit la caméra ou un enregistrement SVO (lecture cadencée, pause, seek, changement de scène).
- Envoie pour chaque frame : l'image gauche en JPEG 1280×720 et la depth en millimètres (uint16, 640×360 ou 1280×720).
  En option : le matte RVM des personnes et les objets détectés par le ZED SDK.
- Repère : celui de la caméra gauche, `RIGHT_HANDED_Y_UP`, en mètres, regard vers −Z (le même que three.js). La depth
  est la distance le long de l'axe Z, pas la distance euclidienne.
- Réglages de la depth par défaut (`DEPTH_SETTINGS`) : NEURAL, stabilization 30, confidence 95, texture confidence 100,
  **fill on**, drop saturated on, depth 640×360, caméra live HD720 à 30 fps.

### Le protocole WebSocket

- **Info (JSON texte)**, envoyée à la connexion et après chaque changement : `width`, `height`, `depthWidth`,
  `depthHeight`, `fx`, `fy`, `cx`, `cy`, `scenes`, `scene`, `live`, `fps`, ainsi que les réglages `depth`, `matting`
  et `detection`.
- **Frame (binaire)** :
  ```
  [kind u8][flags u8][position u32, 0xFFFFFFFF = live][depth u16 mm × depthWidth × depthHeight]
  [blocs optionnels, chacun [longueur u32][octets], dans cet ordre : objets JSON (flag 2), masques PNG (flag 4),
   matte JPEG (flag 1)][JPEG couleur jusqu'à la fin]
  ```
  La depth est envoyée ligne du haut en premier. Une `DataTexture` three.js n'est pas retournée, donc il faut lire à
  `1 − v`.
- **Page → bridge (JSON)** : `control {playing, speed}`, `scene`, `seek {position}`, `depth`, `matting`, `detection`,
  `floor` (détection du sol).

### Le pipeline d'occlusion sur `main`

| Étape | Où | Ce qu'elle fait | Défauts |
| --- | --- | --- | --- |
| 1 · Personnes | `Occluder.ts`, une passe GPU à la résolution de la depth | Retire les personnes (matte RVM) de la depth, avec leur halo (pixels voisins à ±max(0,15 m ; 3 %) de leur profondeur). Une personne occlut avec la moyenne de sa depth et l'alpha du matte comme couverture. | Matting désactivé par défaut |
| 2 · Sol | `Ground.ts`, dans le shader de chaque matériau | Un point réel à moins de la marge au-dessus du plan « ground » n'occlut jamais, contre le bruit du sol | Marge 0,15 m |
| 3 · Test | `Occlusion.ts`, injecté dans les matériaux (`onBeforeCompile`) | Caché si la depth réelle est plus proche de plus que le bias. Les réponses des 16 texels voisins sont mélangées (B-spline cubique), coupe à 0,5, antialiasée par `fwidth`. | Bias 0,3 m, edge shape Smooth, softness 1 px |

Autres briques de la page : `ZedCamera` (projection construite depuis les intrinsèques), plans par enregistrement
(`default-planes.json`, posés en 4 clics ou par **Detect ground plane** avec `find_floor_plane`), détection d'objets
ZED, capteur laser factice (`Sensor.ts`, `sensors.json`), grille de sphères (`Spheres.ts`), timestamps.

**Le live n'a aucun plan** : les plans sont rangés par nom de scène, et `default-planes.json` n'a pas d'entrée
`"Live camera"`. Les EPIC_1/2/3 ont chacun 2 plans au sol (vert 3,14 × 3,43 m, rouge 4,62 × 3,0 m, à environ 3,3–3,7 m).

## Ce qui a été essayé, puis retiré

| Essai | Trace | Résultat | Décision |
| --- | --- | --- | --- |
| Étape « Background » : fond vide capturé (médiane de quelques secondes de depth et couleur), utilisé là où rien n'est devant | `f787fb8` (`Background.ts`, `Capture` dans `bridge.py`) ; données dans `backgrounds/` | Moins de scintillement et de halos sur le statique, mais le rendu final s'améliore à peine | Retiré |
| Filtre temporel + accrochage des bords aux contours couleur | `47169b9` (`DepthFilter.ts`) | Gain insuffisant pour sa complexité | Retiré |
| Étape « Holes » : bouche les trous de depth par la moyenne des voisins | `0fb81bb` (`Occluder.ts`) | Remplacée par le fill du ZED SDK | Retirée ; **fill on** par défaut |
| Murs comme occulteurs invisibles (plans statiques à la place de la depth) | Non commité, annulé par l'utilisateur | « Pas de bénéfice visuel fort » | Abandonné |
| Depth à 1280×720 au lieu de 640×360 | Réglage existant | Marches deux fois plus petites, mais bords « toujours assez mauvais » | Gardé comme option |
| Mélange bilinéaire sur 4 px | Version antérieure du test | « Mieux mais pas net », flou « pâteux » | Remplacé par Smooth + softness |
| Matte RVM pour les bords | Étape 1 sur `main` | Bon sur les personnes, mais ne couvre pas les corps de test (pavés) ni les petites personnes lointaines (moins de 100 px environ) | Ne suffit pas seul |

## Branche `depth-occlusion` : app minimale et expériences de bords

### L'app minimale

L'utilisateur a voulu repartir de zéro pour comprendre chaque étape. `web/src/App.ts` ne contient que ceci :

- un `WebGLRenderer` et une `PerspectiveCamera` dont la projection vient des intrinsèques (near 0,05, far 50) ;
- un plan vidéo enfant de la caméra, à 0,9 × far, dimensionné et décalé depuis fx, fy, cx, cy, avec un `ShaderMaterial`
  (`vertex.glsl`, `fragment.glsl`) ;
- la couleur en `Texture`, la depth en `DataTexture` float `RedFormat`, en mètres, filtrage nearest ;
- une scène virtuelle avec les 2 plans EPIC codés en dur. Ils sont dessinés quelle que soit la scène, donc ils ne sont
  justes que sur EPIC_1/2/3.
- Tweakpane :
  - **🖼️ View** : composite, composite (SDF edges), SDF mask, video rgb, video depth, filtered depth, composite depth ;
  - **⏩ Playback** : Pause/Play, numéro de frame, aller à une frame ;
  - **🧪 SDF edges** et **🧪 Depth filter**.

**Principe du compositing**, différent de `main` qui teste dans chaque matériau :

1. La scène virtuelle est rendue dans un `WebGLRenderTarget` avec une `DepthTexture` (MSAA 4).
2. Le shader du plan vidéo linéarise cette depth : `viewZ = -perspectiveDepthToViewZ(d, near, far)`, en mètres. Elle
   est directement comparable à la depth ZED, puisque les deux mesurent la distance le long de Z.
3. Par pixel, le shader affiche la couleur virtuelle si le virtuel est devant, la vidéo sinon.

L'avantage est d'avoir un seul endroit pour le test, indépendant des matériaux. La limite : un pixel ne garde qu'une
profondeur virtuelle, donc rien de transparent.

### Bords SDF et lissage gaussien (la piste la plus prometteuse)

Le code est dans `fragment.glsl` (`occludesAt`, `sdfHidden`, `smoothedHidden`), affiché par les vues *composite (SDF
edges)* et *SDF mask*. Le seuil du test est la profondeur du fragment virtuel lui-même. Cela marche donc pour tout objet
réel (personnes **et** corps de test), à toute distance, et aussi pour les intersections (un plan virtuel qui traverse
un objet réel).

1. **Distance signée exacte**, sans lissage : pour les 4 texels de depth qui entourent le fragment, la distance au texel
   le plus proche de réponse opposée, mélangée en bilinéaire, coupée à 0.
   - **Constat :** la ligne 0 d'un champ de distance exact *est* l'escalier. Seules les diagonales à marches de 1 pixel
     sont redressées, ce qui explique pourquoi le « radius » n'avait aucun effet visible, même à 50.
2. **Lissage gaussien** : moyenne gaussienne des réponses binaires (1 = occlut) sur un rayon de 2σ, puis **coupe dure**.
   - Les longs escaliers deviennent des courbes lisses, et le bord reste net et aliasé, pas flou.
   - **Coût :** les coins s'arrondissent, et les détails plus fins que σ (doigts, interstices) maigrissent ou
     disparaissent.
   - **Érosion :** couper à `1 / (1 + exp(−1,702 · erode / σ))` (approximation logistique de la fonction de répartition
     gaussienne) déplace le bord de `erode` pixels vers l'intérieur. Cela compense l'élargissement des objets proches
     par la stéréo.
   - **Coût GPU :** jusqu'à (2·reach + 2)² lectures par fragment virtuel, sans sortie anticipée (`MAX_SMOOTHING_REACH`
     = 8).
3. **Retour de l'utilisateur :** « vraiment super ». Il reste du bruit, venu des valeurs de depth elles-mêmes, surtout
   aux intersections rasantes (une personne qui coupe le plan vert).

Réglages : **smooth edges**, **smoothing (px)** (σ, de 0 à 4 ; 0 = distance seule), **erode (px)** (de −2 à 3),
**bias (m)** (0,05 par défaut ici), **mask depth (m)**. Aucune valeur retenue n'a été consignée : à refixer sur place.

### Filtre bilatéral de la depth

Le code est dans `depthFilter.glsl` : une passe à la résolution de la depth, rendue dans une cible float, avant le test.

- Chaque pixel devient une moyenne de ses voisins, pondérée par une gaussienne spatiale (en pixels) multipliée par une
  gaussienne d'écart de profondeur (en mètres).
- Il lisse le bruit à l'intérieur d'une surface sans mélanger un premier plan avec le fond.
- Il ignore les pixels inconnus (0) et trop lointains (60 m ou plus).
- Réglages : **filter** (off par défaut), **spatial** (2 px), **range** (0,05 m). La vue *filtered depth* montre sa
  sortie brute.
- **État :** écrit pour réduire le bruit aux intersections. Aucun retour de l'utilisateur n'a été consigné.

### Branche `depth-occlusion-sdf-jfa` : variante par jump flooding

`DepthSdf.ts` sur la branche `depth-occlusion-sdf-jfa`, en plusieurs passes à la résolution de la depth :

1. Masque de premier plan : depth plus proche qu'un seuil fixe.
2. Jump flooding : plus proches pixels de premier plan et de fond.
3. SDF : distance au bord en R, depth du premier plan le plus proche en G, depth du fond le plus proche en B.
4. Flou gaussien optionnel de R.

**Limite :** le seuil est une profondeur unique, pas celle du fragment virtuel. La version locale de la branche l'a
remplacée.

### Diagnostic des bords en escalier

- Les bords sont **élargis et bruités dans la depth stéréo elle-même**. Agrandir la depth dans le bridge ne l'aurait pas
  corrigé : l'information n'y est pas.
- Deux causes distinctes :
  - les marches des pixels de depth, environ 3 px écran par pixel de depth à 640×360. Le lissage SDF les traite.
  - le bruit de valeur, qui fait onduler les intersections presque tangentes. Il faut le traiter avant le test (filtre
    bilatéral, temporel).
- **Pistes non testées :**
  - lissage temporel du résultat ou de la depth ;
  - suréchantillonnage guidé par la couleur (joint bilateral upsampling, guided filter), qui accrocherait les bords
    aux contours de la vidéo 1280×720 ;
  - NEURAL_PLUS.

## Pièges et leçons techniques

- **Uniform et texture `null` :** un uniform créé avec une texture `null` ne voit pas la texture créée plus tard. Il
  faut réassigner `uniform.value` à chaque création, ou utiliser un objet `{ value }` partagé.
- **Espaces colorimétriques :**
  - une texture `SRGBColorSpace` est décodée en linéaire à la lecture ;
  - un `ShaderMaterial` doit alors finir par `#include <colorspace_fragment>`, sinon l'image est trop sombre ;
  - les render targets stockent du linéaire ;
  - ne rien convertir des deux côtés donne le même résultat pour une simple recopie de la vidéo.
- **Depth buffer non linéaire :** avec near 0,05 et far 50, un objet à 3 m vaut environ 0,98, d'où une image toute
  blanche. Il faut linéariser avec `perspectiveDepthToViewZ` et utiliser les near/far de la caméra virtuelle, pas
  l'intervalle d'affichage de la depth ZED.
- **`RenderTarget.setSize`** libère la cible ; three.js redimensionne sa `DepthTexture` au rendu suivant.
- **Matrices des plans :** `mesh.matrixAutoUpdate = false` et `matrix.fromArray(...)` ;
  `BoxGeometry(width, height, thickness)`, l'épaisseur poussant vers la caméra.
- **Changement de résolution caméra = changement de champ de vue :** HD2K et HD1080 recadrent le capteur, HD720 et VGA
  le regroupent (binning) sur un champ plus large. Il faut toujours reconstruire la projection depuis les intrinsèques
  de chaque message info.
- **Matériel :** il faut un port USB 3 natif. Un câble USB-A vers USB-C fonctionne ; un câble USB-C vers USB-C a donné
  une erreur à l'ouverture de la caméra.
- **Coûts mesurés** (RTX 3060 laptop) : depth NEURAL environ 24 ms, RVM 640×360 environ 12 ms, détection multi-class
  fast environ 10 ms. Les passes navigateur n'ont pas de coût mesurable. Specs recommandées : voir le README.

## Calibration extrinsèque : placer un repère réel dans la vidéo

**Besoin exprimé :** un nuage de points 3D dont l'origine est liée à un objet physique (le capteur réel, par exemple)
doit être composé dans la vidéo. Il faut donc la pose de cet objet dans le repère de la caméra.

| Méthode | Principe | Commentaire |
| --- | --- | --- |
| Mire fiduciaire (ArUco / ChArUco) + `solvePnP` (IPPE) | Mire collée à un endroit connu de l'objet | La plus simple et précise ; recommandée |
| Correspondances de points + Kabsch / Umeyama | Quelques points connus dans les deux repères (clics dans la depth) | Sans mire, précision limitée par la depth |
| ICP | Aligne le nuage de points sur la depth ZED | Il faut une bonne pose initiale |
| Cible déplacée dans le champ du capteur | Le capteur et la ZED voient la même cible | Utile pour un capteur sans géométrie visible |
| Gizmo manuel | Comme le capteur factice de `main` (`Sensor.ts`) | Déjà en place, approximatif |

**Essai ChArUco (code jeté, à refaire) :**

- La mire imprimée vient de calib.io : 8 × 11 cases de 15 mm, marqueurs de 11 mm, `DICT_4X4`, legacy coché, 200 ×
  150 mm.
- Paramètres OpenCV : `CharucoBoard((11, 8), 0.015, 0.011, DICT_4X4_250)` avec `setLegacyPattern(True)`.
- Repère de la mire dans OpenCV 5 : origine au coin haut-gauche, X le long des colonnes, Y vers le bas des lignes, Z
  dans la mire.
- La pose OpenCV (X droite, Y bas, Z avant) passe dans le repère de la page en inversant Y et Z.
- **Validation sur image synthétique à 0,35 m :** pose à 0,3 mm près, erreur RMS 0,36 px. Sur la mire générée, 44
  marqueurs et 70 coins ont été détectés.
- **Limite de taille :** il faut environ 25 à 30 px par côté de marqueur, avec px ≈ fx · taille / distance et fx ≈ 500
  en HD720. Des marqueurs de 11 mm ne sont lisibles qu'à moins de 40 cm environ. Pour la scène (3 à 5 m), il faut une
  mire bien plus grande, ou des marqueurs ArUco isolés de 30 cm ou plus.

## Non validé, questions ouvertes

- Les bords SDF et le filtre bilatéral n'existent que dans l'app minimale (compositing en une passe). Ils ne sont
  intégrés ni au pipeline de `main`, ni au matte RVM, ni au sol. Aucun réglage final n'est fixé.
- Le comportement des corps de test (pavés) n'a pas été vérifié spécifiquement ; il n'existe pas d'enregistrement qui
  en contienne. En théorie la piste SDF les traite comme tout objet, mais leurs arêtes vives seront arrondies par le
  lissage.
- Le capteur laser réel : son format de données, son transport et sa calibration sont inconnus. Seul le capteur factice
  existe.
- La calibration n'a pas été testée sur la vraie mire dans la vraie scène.

## Recommandations pour le produit final

- **Occlusion :** partir du test « réponses binaires lissées par une gaussienne, puis coupe dure, avec érosion »
  (`smoothedHidden`), seuil = profondeur du fragment virtuel. C'est la seule approche qui ait donné des bords à la fois
  lisses et nets, et elle traite personnes et corps de test de la même façon.
  - Le mettre dans une passe de compositing unique (comme `depth-occlusion`), ou dans un chunk de shader commun aux
    matériaux (comme `Occlusion.ts` sur `main`) s'il faut de la transparence.
- **Avant le test :** un filtre de la depth qui préserve les bords (bilatéral déjà écrit), puis tester le lissage
  temporel et le suréchantillonnage guidé par la couleur.
- **À garder de `main` :**
  - le test du sol (marge 0,15 m), indispensable pour les objets posés au sol ;
  - la projection depuis les intrinsèques ;
  - le fill du ZED SDK activé.
- **Matte RVM :** optionnel, en complément pour les personnes seulement, et sous licence GPL-3.0 : à vérifier pour un
  produit.
- **Calibration :** mire ArUco ou ChArUco de grande taille fixée sur l'objet à repérer, `solvePnP` IPPE, pose stockée
  par installation. Prévoir un gizmo manuel pour l'ajustement fin.
- **Matériel :** port USB 3 natif sur la carte mère, câble testé, ou extension USB 3 active ou fibre si la caméra est
  loin.

## Fichiers utiles

| Fichier | Rôle |
| --- | --- |
| `bridge.py` (`main`) | Lecture ZED / SVO, réglages, protocole, matting, détection, sol |
| `web/src/Occluder.ts`, `Occlusion.ts`, `Ground.ts`, `People.ts` (`main`) | Pipeline d'occlusion en 3 étapes |
| `web/src/ZedCamera.ts`, `Feed.ts` (`main`) | Projection depuis les intrinsèques ; textures vidéo, depth et matte |
| `web/src/Plane.ts`, `PlaneTool.ts`, `Recordings.ts`, `Sensor.ts`, `Spheres.ts` (`main`) | Contenu de test |
| `web/public/default-planes.json`, `sensors.json`, `timestamps.json` (`main`) | Données par enregistrement ; `default-planes.json` est aussi lu par le prototype Unity |
| `web/src/App.ts` (`depth-occlusion`) | App minimale : compositing, lecture, panneaux d'expériences |
| `web/src/fragment.glsl` (`depth-occlusion`) | Compositing, bords SDF, lissage gaussien, vues de debug |
| `web/src/depthFilter.glsl` (`depth-occlusion`) | Filtre bilatéral |
| `README.md` (`main`) | Référence de tous les réglages, installation, specs, idées mises de côté |
