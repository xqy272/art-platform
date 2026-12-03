extends Node2D

const DIRECTIONS: Array[String] = ["east", "southeast", "south", "southwest", "west", "northwest", "north", "northeast"]
var spec: Dictionary
var player: CharacterBody2D
var sprite: AnimatedSprite2D
var effect: Node2D
var marker_texture: Texture2D
var hud: Button
var subtitle: Label
var target_points: Array[Vector2] = []
var signaled: Array[bool] = [false, false, false]
var pixel: bool
var screen: Vector2
var direction: String = "south"
var action_locked: bool
var pulse: float = 0.0
var current_signal: int = -1
var event_count: int = 0

func _ready() -> void:
    spec = JSON.parse_string(FileAccess.get_file_as_string("res://demo.json"))
    pixel = bool(spec["pixel"])
    screen = Vector2(float(spec["width"]), float(spec["height"]))
    player = CharacterBody2D.new()
    player.z_index = 3
    player.position = Vector2(49, 72) if pixel else Vector2(84, 348)
    player.motion_mode = CharacterBody2D.MOTION_MODE_FLOATING if pixel else CharacterBody2D.MOTION_MODE_GROUNDED
    player.collision_layer = 2
    player.collision_mask = 1
    add_child(player)
    sprite = get_node("actor/AssetScene/Asset")
    sprite.reparent(player, false)
    sprite.position = Vector2.ZERO
    sprite.connect("art_event", _on_art_event)
    sprite.animation_finished.connect(func() -> void: action_locked = false)
    var hitbox := CollisionShape2D.new()
    var rect := RectangleShape2D.new()
    rect.size = Vector2(10, 9) if pixel else Vector2(27, 32)
    hitbox.position = Vector2(0, -4) if pixel else Vector2(0, -16)
    hitbox.shape = rect
    player.add_child(hitbox)
    effect = $effect
    effect.visible = false
    target_points.assign([Vector2(99, 127), Vector2(174, 79), Vector2(258, 180)] if pixel
        else [Vector2(224, 354), Vector2(470, 354), Vector2(668, 354)])
    marker_texture = load("res://signal-beacon.png")
    for example: Node in $hud.get_children():
        if example is Button and example.name != "Example0":
            example.hide()
    hud = $hud/Example0
    hud.position = Vector2(0, 0)
    hud.custom_minimum_size = Vector2(143, 27) if pixel else Vector2(239, 37)
    hud.add_theme_font_size_override("font_size", 12 if pixel else 20)
    hud.pressed.connect(_act)
    var overlay := CanvasLayer.new()
    overlay.layer = 4
    add_child(overlay)
    $hud.reparent(overlay, false)
    subtitle = Label.new()
    subtitle.position = Vector2(14, screen.y - (30 if pixel else 48))
    subtitle.add_theme_font_size_override("font_size", 10 if pixel else 15)
    subtitle.add_theme_color_override("font_color", Color("#fff0cb"))
    subtitle.add_theme_color_override("font_shadow_color", Color("#08111f"))
    subtitle.add_theme_constant_override("shadow_offset_x", 2)
    subtitle.add_theme_constant_override("shadow_offset_y", 2)
    overlay.add_child(subtitle)
    _show_status()
    _play("idle")

func _show_status() -> void:
    hud.text = "%s   %s/3" % [spec["title"], signaled.count(true)]
    if signaled.count(true) == 3:
        subtitle.text = "All beacons lit.   R: restart"
    elif pixel:
        subtitle.text = "Move: arrows   Signal at a beacon: Enter"
    else:
        subtitle.text = "Move: arrows   Jump: Up   Signal at a beacon: Enter"

func _play(action: String) -> void:
    var label: String = action + "_" + (direction if pixel else "right")
    if sprite.sprite_frames.has_animation(label) and (sprite.animation != label or not sprite.is_playing()):
        sprite.play(label)

func _unhandled_key_input(event: InputEvent) -> void:
    if event is InputEventKey and event.pressed and event.keycode == KEY_R:
        get_tree().reload_current_scene()
    if event.is_action_pressed("ui_accept"):
        _act()

func _physics_process(delta: float) -> void:
    var move := Input.get_vector("ui_left", "ui_right", "ui_up", "ui_down")
    if pixel:
        if move.length() > 0.1 and not action_locked:
            var index: int = posmod(roundi(move.angle() / (PI / 4.0)), 8)
            direction = DIRECTIONS[index]
        player.velocity = move * 95.0
    else:
        player.velocity.x = move.x * 185.0
        player.velocity.y = minf(590.0, player.velocity.y + delta * 940.0)
        if player.is_on_floor() and Input.is_action_just_pressed("ui_up") and not action_locked:
            player.velocity.y = -340.0
        if absf(move.x) > 0.1:
            sprite.scale.x = -1.0 if move.x < 0.0 else 1.0
    player.move_and_slide()
    player.position.x = clampf(player.position.x, 10.0, screen.x - 10.0)
    if player.position.y > screen.y + 64.0:
        player.position = Vector2(84, 344)
    if not action_locked:
        if not pixel and not player.is_on_floor():
            _play("jump")
        else:
            _play("run" if absf(player.velocity.x) + absf(player.velocity.y) > 4.0 else "idle")
    pulse = maxf(0.0, pulse - delta)
    if pulse <= 0.0:
        effect.visible = false
    queue_redraw()

func _act() -> void:
    if action_locked:
        return
    current_signal = -1
    for i: int in range(target_points.size()):
        if player.position.distance_to(target_points[i]) < (34.0 if pixel else 75.0) and not signaled[i]:
            current_signal = i
            break
    action_locked = true
    _play("attack")

func _on_art_event(name: String, _payload: Variant) -> void:
    if name != "signal":
        return
    event_count += 1
    if current_signal >= 0:
        signaled[current_signal] = true
        _show_status()
    var target: Vector2 = target_points[current_signal] if current_signal >= 0 else player.position
    effect.position = target - Vector2(160, 120)
    var render: Node = effect.get_node("AssetScene")
    if render.has_method("restart_effect"):
        render.call("restart_effect")
    effect.visible = true
    pulse = 0.55
    current_signal = -1

func _draw() -> void:
    if not is_instance_valid(player) or marker_texture == null:
        return
    # Draw behind imported tile layers only where scene field is open; prop
    # sprites are also emitted above terrain via separate Marker nodes.
    for i: int in range(target_points.size()):
        var target := target_points[i]
        if not signaled[i]:
            draw_arc(target, 8.0 if pixel else 18.0, 0.0, TAU, 18, Color("#f3c885"), 1.0)

func _process(_delta: float) -> void:
    if not is_instance_valid(player) or marker_texture == null:
        return
    for i: int in range(target_points.size()):
        var name_id := "Beacon" + str(i)
        var prop: Sprite2D = get_node_or_null(name_id)
        if prop == null:
            prop = Sprite2D.new()
            prop.name = name_id
            prop.texture = marker_texture
            prop.z_index = 2
            prop.position = target_points[i] - Vector2(0, 10 if pixel else 25)
            add_child(prop)
        prop.modulate = Color.WHITE if signaled[i] else Color("#9ba9b0")
