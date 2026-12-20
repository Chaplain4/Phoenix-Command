# Hex Map Editor

Тактическая карта: многослойная гекс-сетка, токены бойцов, фоны, аннотации, лестницы между слоями.

Подписи тулбара, слоёв и боевой панели карты идут через локальный `tr()` (`phoenix_command/gui/i18n/`). Язык хранится в QSettings `ui/language` и не синхронизируется. Имена слоёв, токенов и персонажей остаются как в данных.

## Ключевые файлы

| Файл | Назначение |
|------|------------|
| `phoenix_command/gui/widgets/hex_map_view.py` | `HexMapView`: category panel, тулбар, тонкий host façade; drag via `map_interaction`; fill/erase/geo/stair → commands |
| `phoenix_command/gui/widgets/map_editor_commands.py` | Qt-free fill/geo/stair commands (`bool` via `EditHistory.revision`); мутации только в `layer_edit` / `layers_edit` |
| `phoenix_command/gui/widgets/map_eraser.py` | Qt-free objects eraser (`erase_objects_rect` → `bool`) |
| `phoenix_command/gui/widgets/map_interaction.py` | `MapInteractionController`: PAINT/RUBBER/ANNOTATE/RULER/GIZMO; `cancel_all` |
| `phoenix_command/gui/widgets/editor_category_panel.py` | `EditorCategoryPanel`: overlay-панель категорий Map / Terrain / Objects / Tokens |
| `phoenix_command/gui/widgets/hex_map_annotations.py` | `AnnotationOverlayController`: live preview, PNG overlay, pixel-based eraser |
| `phoenix_command/gui/widgets/hex_map_ruler.py` | `RulerOverlayController`: transient ruler overlay |
| `phoenix_command/gui/widgets/hex_map_scene.py` | `HexMapScene`: рендер слоёв; `rebuilt` (drop refs) + `rebuild_finished` (redraw overlays) |
| `phoenix_command/gui/widgets/token_graphics.py` | `TokenGraphicsItem` (facing, drag, scale_x/y) |
| `phoenix_command/gui/widgets/transform_gizmo.py` | `TransformGizmoItem`: рамка + 8 handles + шпага вращения |
| `phoenix_command/gui/widgets/hex_map_modes.py` | `EditorCategory`, `EditMode`, константы |
| `phoenix_command/gui/dialogs/map_dialogs.py` | Диалоги слоёв, фона, токенов (пресеты изображений), лестниц |
| `phoenix_command/gui/utils/token_presets.py` | Загрузка built-in top-down пресетов |
| `phoenix_command/gui/assets/tokens/` | PNG: 5 factions × 6 weapons (assault/rifle/smg/lmg/shotgun/rpg) |
| `phoenix_command/session/domains/map_state.py` | `MapState`, `MapLayer`, `BackgroundImage`, `LayerStair` |
| `phoenix_command/session/domains/token_state.py` | `TokenPlacement`, `TokenState` |
| `phoenix_command/gui/utils/hex_geometry.py` | Геометрия сетки, layout фона, `facing_to_degrees` / `degrees_to_facing`, `clamp_token_display_size` |

## Модель данных

### `BackgroundImage` (на слой)

- `fit_mode`: `manual` | `fit_grid` | `stretch_grid`
- `scale_x`, `scale_y`, `offset_x`, `offset_y`, `rotation`, `opacity`
- Legacy: поле `scale` дублирует `scale_x` при загрузке старых save
- On-canvas правка (Map → Select) пишет в эти поля и принудительно ставит `fit_mode=manual`; диалог Background… остаётся

### `MapLayer`

- `kind`: `ground` | `floor` | `basement` | `trench` — floor/basement imply a **ceiling** for blast (Table 5B room vs open trench)
- `has_ceiling`: `null`/omitted = auto from kind; `true`/`false` = override (Layer Manager: Auto / Yes / No)
- `annotations_b64` / `annotations_mime` — PNG-оверлей свободного рисования поверх фона (фон не меняется)
- `stairs`: `dict["q,r"] → LayerStair` — связь с другим слоем; при постановке создаётся зеркальная лестница и на целевом слое
- `conditions`: `dict["q,r"] → HexCondition` — модификаторы видимости (Table 4C) по зонам
- `default_visibility` — базовый visibility modifier для всего слоя; `conditions` хранят только отклонения от него
- `obstacles`: заливка всего гекса (не маркер в центре)
- `walls`: `"q,r:edge"` (ребро 0–5, GUI/screen-CW) или `"q,r:hex"` (сплошной барьер на клетке); lookup LOS/дверей/движения через `wall_on_edge` (обе стороны). `Opening` — `sill_height/head_height`, опционально `material` (glass/door leaf); `broken`/`open` прорезают LOS; закрытое окно = glass slab
- `geometry`: free-form walls/bodies (`GeoWall` / `GeoBody`, px, quantize 0.01); empty on v3 load. Runtime meters via `phoenix_command/geometry.GeoWorld`; LOS via `geometry/los.py` + `gather_barrier_crossings` (legacy + geo when `geometry.los=on`). Openings use polyline `s0/s1`; each GeoBody emits one PF. Call sites pass `house_rules`+`revision` via `GameState.los_call_kwargs()`; Options toggle `geometry.los`.
- Chunk 10 doors: `GeoOpening.door` (`GeoDoorLeaf`, `angle_deg`; no `ajar` state). `to_dict` omits `door` when absent. Closed/`locked` geo door cuts the wall span and inserts a `door_leaf` segment with its own `element_id` (`{wall}:leaf:{s0}:{s1}`); LOS/weapon/movement do not apply opening gaps to the leaf. Open/Kick/Crack search geo doors within ~1 m before hex edges. `crack_door` is 1 AC and leaves `state=closed` at 30°. With `hr.body_footprint=on`, Crack refuses (`door_swing_blocked`) when that 30° leaf hits the opener, independent of `hr.door_swing`; a pending Crack rechecks on complete and refunds `pending_progress_ac`. `hr.door_swing` (`off`/`warn`/`block`, default `off`) sits before `hr.lateral_occlusion` and still covers other bodies. A refused legacy door is not given a `door` key.
- Phase 1b / §5.5 (chunk 5): `hr.lateral_occlusion` (`on` default) — 3 columns (L/C/R) × 5 heights → Table 4E Look/Fire Around; `off` = center ray only. Side-band PF via `cover_pf_for_location(..., column_crossings, lateral_table4e=fire_around|look_around)` + angle-based L/C/R (facing×fire normal, `grid`-aware). Mixed nonblocking+blocked → not blocked. Geo rays originate at muzzle tip when weapon ready produces a segment; cover heights use stance+ready dz (`cover_muzzle_z`). Preview and fire-time LOS share `check_los_from_shooter`. SessionMeta only (not map files); Options host-only.
- Editor Objects: **Geo Wall** / **Geo Body** / **Geo Open** / **Geo Door** / **Geo Edit** / **Geo Poly** / **Geo Preset** (`geo_tools.py`, `geo_edit.py`); draft overlay + `status_message` length in m; Enter/double-click finishes wall; Shift snaps 15°; snap 0.25 m and hex edges (quantized to 0.01 px so undo ignores sub-quantum jitter); Objects Eraser + Ctrl+Z for geometry; Geo Open places ~0.9 m window at click; Geo Door places a closed leaf; GEO_EDIT drag/split remaps opening meters (shorten past the opening is rejected; lengthen keeps meters); hover overlays do not call `_rebuild_scene`; `OverlayManager.drop_refs` clears `_geo_hover_items` (and sweep) after `scene.clear()`, and `redraw` refreshes hover only in GEO_EDIT/DOOR/POLY/PRESET when a cursor is set; confirm if changing meters/hex with existing geometry
- Combat (chunk 3): `TokenCombatRuntime.weapon_ready` + `geometry/weapon_ready.py` / `geometry/weapon.py`; facing/`change_weapon_ready` gated by `hr.weapon_sweep` (`block` default); Table 4B ready ALM via `hr.ready_positions` (`on` default, **ALM only** — not muzzle XY / LOS origin). Status label shows `Ready: …`; block reasons on status bar.
- Combat (chunk 6): Aim only from `shouldered` / `pistol_extended`. `draw_*_holster` → `pistol_compressed`; `grab_slung_weapon` / `pick_up_weapon` → `compressed` (long) or `pistol_compressed` (pistol). Then `change_weapon_ready` 1 AC. Hotkeys with map focus, own token, Combat mode: **A** Aim 1 AC; **1–4** ready poses without holstered; **H** holstered. Same `combat_action_requested` path as CombatMapBar (guest intent unchanged). Ready menu remains.
- Combat (chunk 7): Shot Preview aim-point combo only when `hr.aim_point=on`; default `off` stays CENTER_MASS / RAW. Host fills `PendingShotPreview.aim_region` + `called` (`T_part`/`T_body`/σ/bands/`silhouette_id`/θ). Guest shows host numbers, does not roll. Unavailable parts are disabled with the 50 cm² reason. Confirm/dispatch NACK `aim_unavailable`. Options host-only: `hr.aim_point`, `hr.aim_drift`, `hr.stray_rounds`.
- `visible`, `opacity` — видимость слоя в стеке

### `MapState`

- `hide_inactive_layers` — в UI «Hide inactive»: рисуется только активный слой
- `active_layer_id`, `layers[]`, `grid` (`HexGridConfig` с `meters_per_hex`)
- `edge_convention`: `"screen_cw_v1"` — индексы рёбер совпадают с GUI (`hex_corners` / `nearest_edge`, обход по часовой, Y вниз). Канон в `simulations/hex_frame.py` (`EDGE_NEIGHBORS`, `wall_on_edge`, `edge_toward`). Map-only file `schema_version` ≥ **4** (+ `MapLayer.geometry`); v3 loads with empty geometry. Unknown/newer map schema → clear `ValueError` (upgrade message), not a traceback. **session** `schema_version` остаётся 1. Скриптовые/немигрированные: **сначала** `tools/migrate_edge_convention.py --from engine`, **потом** правки в GUI. Без `--force` идемпотентно (уже `screen_cw_v1` → no-op). `--force` **всегда** remaps ключи один раз (в т.ч. односторонние стены); пишет `edge_keys_migrated_from=engine`, повторный `--force` отказывается. **Не** запускать `--force` на картах из редактора — сломает стены. Файлы, мигрированные старым CLI (есть `screen_cw_v1`, нет `edge_keys_migrated_from`): **не** `--force`, либо вручную дописать `"edge_keys_migrated_from": "engine"`. Если stamp мешает нужному remap: удалить `edge_keys_migrated_from` (и при необходимости ошибочный `edge_convention`) из JSON. Без `edge_convention`: стены **не** ремапятся при load; поле **не** пишется при save; runtime считает screen-CW; при подозрении на engine — warning в лог. Open→save сохраняет `edge_keys_migrated_from`, если оно было
- Default wall material: `wall_cinder_block` (legacy `cinder_block` нормализуется при load); закрытая дверь без `Opening.material` → exterior wood на structural walls, иначе interior

### `TokenPlacement`

- `size` — диаметр в долях гекса (дефолт 0.35; несколько бойцов на 1 м гексе, пока `hr.hex_capacity=off`)
- `offset_x`, `offset_y` — метры от центра гекса; `+x` вправо, `+y` вниз. Нет ключей в JSON → 0. Уход из гекса сбрасывает offset. `TokenDialog` сохраняет offset, если гекс не менялся
- `hr.body_footprint` (`off`/`on`) и `hr.hex_capacity` (`off`/`geometric`) по умолчанию `off`; ключи стоят перед `hr.lateral_occlusion`. Оба off — прежнее поведение и same-hex skip ствола
- `scale_x`, `scale_y` — aspect относительно `size` (дефолт 1.0); bounding box clamp ≤ 1 гекс (`clamp_token_display_size`)
- `facing` — 0–11 (шаг 30°); подписи в UI: углы `Corner E`, стороны — короткий компас (`N`, `SE`, …) для flat-top
- `image_b64` — растр токена; в `TokenDialog` пресеты по фракциям (NATO / Militant / SWAT / Criminal / RF) × оружие (assault/rifle/smg/lmg/shotgun/rpg), свой файл или Clear
- `side_id` — сторона конфликта (`alpha`, `bravo`, …)
- `controlled_by` — `player_id` гостя; `None` = только хост

## Режимы редактора

### `EditorCategory` (верхний уровень)

Категории вынесены в отдельную вертикальную overlay-панель в нижнем левом углу карты. Основной `WrappingToolbar` содержит только инструменты и служебные кнопки. `HexMapView` теперь в основном координирует состояние, а transient-логика аннотаций и линейки вынесена в отдельные helper-модули.

| Категория | Инструменты |
|-----------|-------------|
| **Map** | Select, Brush, Annot. Eraser |
| **Terrain** | Terrain, Eraser, Condition (+ Terrain... / Visibility..., rubber-band прямоугольником) |
| **Objects** | Obstacle, Wall, Window, Door, Stair, Ruler, Eraser; переключатель **Edge \| Hex** |
| **Tokens** | Select, Token |

### On-canvas transform (`TransformGizmoItem`)

В **Select** появляется голубая OBB-рамка с 8 handles и «шпагой» вращения слева:

| Зона | Действие |
|------|----------|
| Interior | перемещение |
| Углы | пропорциональный scale |
| Середины рёбер | растяжение одной оси (меняет aspect) |
| Шпага | вращение вокруг центра |

- **Map → Select**: клик по фону активного слоя → gizmo; пишет в `BackgroundImage` (свободный угол `rotation`)
- **Tokens → Select**: клик по токену → gizmo вместо жёлтого кольца; move с snap к гексу; resize с clamp ≤ 1 гекс; шпага — свободный угол при драге, на mouse-up snap к `facing` (30°). Колесо мыши по-прежнему крутит facing дискретно (Ctrl+колесо — zoom)
- Gizmo скрыт в Combat и вне Select

### `EditMode` (под-инструменты)

- **Terrain Eraser** — rubber-band прямоугольником; стирает и `terrain`, и `conditions`
- **Objects Eraser / Obstacle** — rubber-band прямоугольником; objects eraser не трогает terrain
- **Wall** в режиме **Hex** — rubber-band; в **Edge** — drag по рёбрам
- **Window / Door** — только Edge; повторный клик по двери циклирует `closed/open/locked`
- **Condition** — находится в категории **Terrain**; `Visibility...` задаёт `default_visibility` для активного слоя и выбирает override для отдельных гексов. В списке override не показывается вариант, совпадающий с default слоя
- **Stair** — клик по гексу → выбор целевого слоя; иконка появляется на обоих слоях
- **Ruler** — зажать ЛКМ, тянуть, отпустить — линия исчезает; работает и в `Combat`
- **Tokens / Select** — см. transform gizmo выше; стрелка facing остаётся на токене

## Аннотации

- **Brush** рисует live-preview во время зажатой ЛКМ, без ожидания отпускания кнопки
- **Annot. Eraser** работает rubber-band прямоугольником в координатах карты, не привязан к гексам, и очищает только annotation overlay

## Пошаговый бой на карте (`impulse_combat`)

- Переключатель **Edit | Combat** вынесен в отдельную overlay-панель в нижнем правом углу карты
- В режиме `Combat` верхний редакторский toolbar и панель категорий скрываются; остаются карта, overlay-переключатель режима и `CombatMapBar`
- **Авторитет боя**: solo (`session_role is None`) и host — полные simulate/refill/Next Impulse; guest только `player_intent`
- При входе в Combat: `ensure_runtime_for_tokens` + `refill_impulse_ac`; status на панели: `AC X.0` (остаток в импульсе), при движении ещё `move N%`
- Первый доступный токен выбирается автоматически → Action combo не пустой
- Клик по гексу с токеном в Combat выбирает токен (hit-test по `q,r`); клик по **врагу** при выбранном стрелке → `declared_target_token_id`
- Движение: Do Action → Move → клик по **соседнему** гексу; `q,r` обновляются только при `move_progress >= 1` (half-hex); на входе в гекс — бесплатный поворот ≤60°
- Маршруты: Plan Route (chain / to hex), Continue / Edit / Clear Route (`map_route.py`); overlay пунктиром. При `hr.body_footprint=on` стоимость гекс-шага включает +2 AC за climbable, посчитанный от симулированной позы входа; после смены мебели или правила `refresh_planned_routes` пересчитывает оставшиеся `step['cost']`.
- Facing: действия 60–120° / firing-stance; колесо в Combat эмитит те же actions; превью дуги free/blocked (`hr.weapon_sweep`); токены как препятствия ствола (`hr.token_obstacles`, `geometry/body.py` footprint) на sweep/muzzle/ready/stance; NACK опционально `reason_code`/`blocked_by`
- Hip (−6) = нет proper `firing_stance_held`; Aim Time независим (snap = 1 без Aim AC)
- Фаза + 4 импульса; **Next Impulse** → refill AC по Table 1E; due TOF projectiles resolve
- `ImpulseCombatEngine`: движение, braced move, facing, routes, open/kick/crack door, geo windows (climb opens a closed window), furniture when `hr.body_footprint=on` (climbable +2 AC, also in route preview), reload/cycle, aim, fire mode, custom action, skip
- **Declare Shot** → синхронизированный `PendingShotPreview` (multi-target / aim hex / arc); Confirm → `map_fire_dispatch` → `single_shot` / `burst_fire` / `shotgun_*` / `three_round_burst` / grenade / AGL; TOF queue с per-target LOS
- Overlay на карте: дуга auto, pattern shotgun, маркер aim hex, declared target, route (очищается при закрытии preview / смене режима)
- `map_los.py` / `map_cover.py` — LOS через препятствия, edge-walls (обе стороны), **hex-walls** (`:hex`); проём на ребре `:hex` прорезает hex-slab; `line_hexes` — cube-lerp; standing silhouette с 0 м (ноги учитываются)
- Движение: `is_in_bounds`, edge doors via `map_movement.edge_blocks_movement`; AC = Table 7A × (`meters_per_hex`/2) после free ≤60° turn; неизвестный `layer_id` → ground, не active UI
- Взрывы (`map_blast.py`): trench по terrain/kind или ≥4 высоким соседям; enclosure rays в гексах карты плюс geo-лучи на высоте 1.2 м; открытая geo-дверь луч не стопит; `geometry.los=off` пропускает geo-enclosure; запал берёт живой `state`/`angle_deg`; blast source height ≈ 0.2 м; тег `indoor` на ground = крыша
- Контекстное меню токена (Edit/Delete/Stair) строится в `HexMapView`, не внутри `TokenGraphicsItem` (Windows crash)
- Подписи токена (`_label`, `_status`) — дочерние `QGraphicsTextItem`: при повороте токена `_sync_overlay_text` контр-поворачивает их и держит якорь (BUG-25). Стрелка facing поворачивается с токеном.
- `TokenDialog`: OK/Cancel в `outer` под `QScrollArea`, не внутри скролла (BUG-26)

## Синхронизация

Карта, токены и `impulse_combat` — части `GameState`, синхронизируются через `GameStateBridge`.

## Файлы на диск

| Меню | Файл | Содержимое |
|------|------|------------|
| Map → Save/Load Map | `*.json` (`file_kind: phoenix_command_map`) | `MapState` (слои, фоны, annotations, terrain, walls, stairs, **geometry**) + `TokenState` + персонажи, привязанные к токенам (`character_name`). **No** `house_rules` in map files |
| Characters → Save/Load Character | `*.json` (`file_kind: phoenix_command_character`) | один `Character` |
| File → Save/Load Session | `session.json` | полный `GameState` (incl. `meta.house_rules`) |

LOS/PF parity baseline (chunk 2 gate): `tests/geometry/baselines/los_pf_parity_v3.json`.

API: [`phoenix_command/session/persistence.py`](../phoenix_command/session/persistence.py) — `save_map_file`, `load_map_file`, `save_character_file`, `load_character_file`.

## Ручное тестирование

Чеклист (редактор + Combat solo): [manual-test-map-combat.md](manual-test-map-combat.md).
