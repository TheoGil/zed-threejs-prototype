# Passation — portrait, zoom et recadrage (prototype ZED + three.js)

Session du 2026-11-13, reprise et commitée le 2026-12-11.

## Contexte

Cette session a ajouté au prototype `zed-threejs-prototype` l'usage d'une ZED 2i tournée à 90° (portrait), puis un zoom
et un recadrage du rendu. Le travail tient en un commit, `bca8af9` (« zoom + recadrage », 2026-12-11), posé sur
`e095ee8`.

- **Lecteurs :** la session Claude qui fusionnera les passations, et les développeurs qui porteront ces fonctions dans
  le produit final (un autre projet, déjà existant).
- **Hors périmètre :** le reste du prototype (occlusion, matting RVM, sol, détection, plans, capteur) date de sessions
  antérieures. Le `README.md` du prototype le décrit, et l'autre session Claude du projet en fait sa propre passation.

Rappel du pipeline : `bridge.py` (Python, ZED SDK) envoie par WebSocket la vidéo couleur, la depth, le matte RVM et les
objets détectés. La page (TypeScript, three.js, Tweakpane) dessine la vidéo en fond et le contenu 3D par-dessus, caché
là où le monde réel est devant lui.

## Les trois changements

| Changement | Où | Réglage | État |
| --- | --- | --- | --- |
| Mode portrait : le bridge redresse tout ce qu'il envoie | `bridge.py` (classe `Orientation`), `ZedSettings.ts` | **ZED depth › orientation** : Landscape, Portrait (turn ↻), Portrait (turn ↺) | Menu vu en navigateur ; rotation vérifiée par test numérique |
| Correctif : la vidéo se figeait au changement d'orientation | `Feed.ts` (`setTextureImage`), `Detections.ts` | aucun | Écrit, non confirmé en navigateur pendant la session |
| Zoom et recadrage du rendu | `Framing.ts` (nouveau), `ZedCamera.ts`, shaders | **Video › aspect** : Video, 16:9, 9:16, 3:2, 2:3 ; **Video › zoom** : 1 à 4 | Calculs vérifiés par test numérique ; non testé en navigateur pendant la session |

Les trois sont dans `bca8af9`. Le typecheck (`tsc`) et la compilation de `bridge.py` passaient au moment du commit.

## Mode portrait

Le bridge tourne d'un quart de tour tout ce qu'il envoie, et la page reçoit un flux 720×1280 déjà droit. Le ZED SDK ne
connaît que le paysage : son seul réglage, `InitParameters.camera_image_flip` (OFF / ON / AUTO), retourne l'image à
180°, pas à 90° (confirmé dans la doc Stereolabs). La depth reste juste avec la caméra tournée, car le SDK la calcule
dans le repère du capteur.

**Ce qui est tourné** (`cv2.rotate` pour les images) :

- les images : couleur, depth, masques de détection ;
- l'entrée de RVM : il reçoit l'image déjà redressée, en 360×640 ou 720×1280, car il détecte mal des personnes
  couchées ;
- les tailles annoncées à la page (`width`/`height`, `depthWidth`/`depthHeight`) et les intrinsèques ;
- les données 3D : position, vitesse et coins 3D des objets détectés ; normale, centre et contour du sol détecté ;
- les boîtes 2D des objets.

La page n'a rien de spécifique au portrait : sa projection et son canvas suivaient déjà les tailles et intrinsèques
envoyées. Le champ `dimensions` des objets n'est pas tourné (la page ne l'utilise pas).

**Formules** (W × H = 1280 × 720 avant rotation ; intrinsèques en convention « indice de pixel », celle du SDK ; repère
caméra Y vers le haut, −Z vers l'avant, comme three.js) :

| Grandeur | Rotation horaire (`portraitCw`) | Rotation anti-horaire (`portraitCcw`) |
| --- | --- | --- |
| Pixel (u, v) | (H − 1 − v, u) | (v, W − 1 − u) |
| fx', fy' | fy, fx | fy, fx |
| cx', cy' | H − 1 − cy, cx | cy, W − 1 − cx |
| Point ou vecteur 3D (x, y, z) | (y, −x, z) | (−y, x, z) |
| Coin de boîte 2D (u, v), coordonnées continues | (H − v, u), puis liste décalée de +1 | (v, W − u), puis liste décalée de −1 |

Le décalage de la liste (`np.roll`) garde l'ordre « sens horaire depuis le coin haut-gauche » : la page place
l'étiquette au milieu des coins 0 et 1. La depth (distance le long de Z) ne change pas.

**Réglage :** clé `orientation` de `DEPTH_SETTINGS` dans `bridge.py` (défaut `landscape`), modifiable depuis la page. Il
ne rouvre pas la caméra : le bridge renvoie ses infos et la frame courante, même en pause.

## Correctif : vidéo figée au changement de taille

Une texture three.js réutilisée ne peut pas changer de taille : il faut la libérer (`texture.dispose()`) quand la taille
de l'image change. Sans cela, la vidéo restait figée sur la dernière frame paysage après le passage en portrait.

- **Cause :** en WebGL2, three.js (r186 dans le prototype) alloue le stockage GPU une seule fois, à la taille de la
  première image (`texStorage2D`, immuable), puis recopie les images suivantes dedans. Une image 720×1280 ne rentre pas
  dans une texture 1280×720 : la copie échoue sans message.
- **Correction :** `setTextureImage(texture, image)` dans `Feed.ts` compare la taille de la nouvelle image à la
  précédente et appelle `dispose()` si elle change ; three.js réalloue la texture au rendu suivant. Elle sert pour la
  vidéo, le matte et les masques de détection.
- **Non concerné :** la depth, dont la `DataTexture` était déjà recréée par `Feed.setDepthSize()` à chaque changement de
  taille.

À reprendre dans le produit final pour toute texture alimentée par un flux dont la taille peut changer (orientation,
résolution, changement de source).

## Zoom et recadrage

Le zoom et le recadrage définissent une fenêtre dans l'image vidéo, et tout le rendu se cale sur cette fenêtre. Le canvas
n'est ni agrandi ni recadré en CSS : il est rendu à la résolution de l'écran, donc le zoom ne coûte rien en performance.

**La fenêtre** (`Framing.ts`), en uv de l'image (0 à 1 depuis le haut-gauche) :

1. Ratio visé T (16:9, 9:16, 3:2, 2:3, ou celui de la vidéo pour « Video ») ; ratio de la vidéo A = largeur / hauteur.
2. Plus grande fenêtre de ratio T dans l'image : si T > A, largeur 1 et hauteur A / T ; sinon hauteur 1 et largeur T / A.
3. Largeur et hauteur divisées par le zoom (1 à 4), fenêtre centrée : x = (1 − largeur) / 2, y = (1 − hauteur) / 2.
4. Le canvas prend le ratio T (`App.resize()`).

**La projection** (`ZedCamera.ts`) montre exactement cette fenêtre. Avec la fenêtre en pixels de l'image (x0, y0, w, h)
et la convention OpenGL :

```
| 2·fx/w   0        1 − 2·(cx − x0)/w     0                     |
| 0        2·fy/h   2·(cy − y0)/h − 1     0                     |
| 0        0        −(far + near)/(far − near)   −2·far·near/(far − near) |
| 0        0        −1                    0                     |
```

Sans recadrage (x0 = y0 = 0, w = W, h = H), on retrouve la projection d'origine. `camera.fov` suit aussi la fenêtre
(2·atan(h / 2fy)), car `TransformControls` dimensionne ses gizmos avec.

**Les consommateurs à brancher** — tout ce qui passait d'un pixel de l'écran à un pixel de l'image :

| Consommateur | Comment il suit la fenêtre |
| --- | --- |
| Fond vidéo (`scene.background`) | `offset` et `repeat` de la texture vidéo ; three.js les applique au fond via `uvTransform` |
| Test d'occlusion (`Occlusion.ts`) | uniform `uScreenToImage` : imageUv = xy + screenUv × zw, pour la depth et le matte |
| Vues de debug (`DepthView.ts`) | même uniform pour lire les textures ; le rayon de la vue Ground reste calculé depuis l'écran |
| Masques de détection (`Detections.ts`) | même uniform dans le shader de l'overlay |
| Placement de plans au clic (`PlaneTool.ts`) | `camera.screenToImage(u, v)` avant `sampleDepth` et `pixelToPoint` |
| Raycasting, gizmos, boîtes 3D et 2D | rien à faire : ils passent par la matrice de projection |

`uScreenToImage` est un `vec4` (offset x, offset y, échelle x, échelle y) en uv depuis le bas-gauche, la convention des
textures three.js. La correspondance projection / `screenToImage` / uniform a été vérifiée par un test numérique (écart
max 1e-16) sur tous les ratios et plusieurs zooms.

## Décisions et alternatives écartées

| Décision | Alternative écartée | Raison |
| --- | --- | --- |
| Rotation dans le bridge | Tourner seulement l'affichage côté page | RVM doit recevoir des personnes debout ; la page n'a ainsi rien de spécifique au portrait |
| `orientation` rangé dans `DEPTH_SETTINGS` | Un canal de réglages dédié | Réutilise la mécanique existante (envoi, validation, renvoi des infos et de la frame) ; pas de réouverture caméra |
| Réglage manuel ↻ / ↺ | Détection automatique par l'IMU | Pas de caméra pour la valider pendant la session ; gardée comme piste |
| Option « Video » par défaut pour l'aspect | 16:9 par défaut | En portrait, un défaut 16:9 recadrerait la vidéo en bandeau dès l'ouverture |
| Fenêtre dans la projection + uniform `uScreenToImage` | Canvas agrandi et recadré en CSS | Le CSS obligerait à rendre jusqu'à 16× plus de pixels à zoom 4 (taille max du canvas atteinte) ; il serait plus simple, mais lourd |
| Zoom centré | Zoom avec déplacement (pan) | Non demandé ; facile à ajouter en décentrant la fenêtre |

## Limites, points non validés et pièges

**Limites connues**

- La détection d'objets du ZED SDK voit toujours l'image couchée : elle trouvera probablement moins bien les personnes en
  portrait. Les modèles intégrés au SDK ne permettent pas de lui donner une image tournée.
- L'orientation est globale : elle s'applique à toutes les scènes et revient à `DEPTH_SETTINGS` au redémarrage du bridge.
  Mélanger des recordings paysage et portrait oblige à la changer à chaque fois.
- Les plans et capteurs placés sur un recording ne sont justes que dans l'orientation où ils ont été placés.
- À zoom 4, l'écran n'affiche qu'environ 320×180 pixels de la vidéo 1280×720 (180×320 en portrait) : l'image est
  visiblement floue.

**Non validé pendant la session** (l'utilisateur a commité ensuite, sans retour explicite) :

- le correctif du gel vidéo, en passant en portrait puis en revenant en paysage ;
- le zoom et le recadrage : alignement des plans sur la vidéo, et placement de points au clic.

**Pièges rencontrés**

- Après une modification de `bridge.py`, il faut relancer le bridge : Vite recharge la page, pas le script Python.
- Tweakpane lève une exception quand un contrôle est lié à une valeur absente. Si la page attend un réglage que le bridge
  n'envoie pas encore, tout le dossier _ZED depth_ reste vide.
- Le gel des textures (voir le correctif) ne produit aucune erreur visible.

## Recommandations pour le produit final

- Reprendre la classe `Orientation` telle quelle (formules ci-dessus) là où le produit lit la caméra, et faire passer
  toute donnée 3D ou 2D issue du SDK par elle.
- Prévoir une orientation par source (par recording ou par caméra) plutôt que globale, et la persister.
- Envisager la détection automatique par la gravité mesurée par l'IMU du ZED, aussi enregistrée dans les SVO. À valider
  sur la caméra : convention de repère des données IMU dans `RIGHT_HANDED_Y_UP`.
- Garder la séparation « fenêtre dans l'image » + `uScreenToImage` pour tout nouveau shader qui lit la vidéo, la depth ou
  le matte à un pixel de l'écran.
- Utiliser une fonction comme `setTextureImage` pour toute texture alimentée par un flux de taille variable.
- Ajouter un pan si le zoom doit viser autre chose que le centre.

## Fichiers du prototype

| Fichier | Rôle dans ces changements |
| --- | --- |
| `bridge.py` | `ORIENTATIONS`, classe `Orientation`, `object_info`, `ZedSource` (intrinsèques, `grab`, `detect`, `find_floor`), matting redressé, `make_info` |
| `web/src/ZedSettings.ts` | Menu **orientation** et type `DepthSettings.orientation` |
| `web/src/Feed.ts` | `setTextureImage` |
| `web/src/Framing.ts` | Fenêtre, contrôles **aspect** et **zoom**, uniform `uScreenToImage`, offset/repeat de la vidéo |
| `web/src/ZedCamera.ts` | Projection sur la fenêtre, `setWindow`, `screenToImage` |
| `web/src/Occlusion.ts` | Test d'occlusion en uv de l'image |
| `web/src/DepthView.ts` | Vues de debug en uv de l'image |
| `web/src/Detections.ts` | Overlay des masques en uv de l'image ; `setTextureImage` pour les masques |
| `web/src/PlaneTool.ts` | Clic converti en uv de l'image |
| `web/src/App.ts` | Création et câblage de `Framing`, ratio du canvas |
| `README.md` | Réglages **orientation**, **aspect** et **zoom** documentés |
