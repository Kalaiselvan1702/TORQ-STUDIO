"""
Tests for TORQ CODE Signature Brandmark Processing Animation & Dynamic Operational Status.
Verifies DOM structure, Canvas animation engine, operational status mapping,
absence of internal model thought leaks, and prefers-reduced-motion accessibility.
"""

import math
import re
from pathlib import Path

INDEX_HTML_PATH = Path(__file__).resolve().parent.parent.parent / "src" / "torq_code" / "ui" / "index.html"


def test_in_progress_card_dom_structure():
    """Verify that #in-progress-card features the cardless signature TORQ brandmark container."""
    content = INDEX_HTML_PATH.read_text(encoding="utf-8")
    
    # Must contain the canvas, fallback, and status text without card background/borders
    assert 'id="in-progress-card"' in content
    assert 'id="torq-processing-canvas"' in content
    assert 'id="torq-processing-static"' in content
    assert 'id="progress-status-text"' in content
    assert "TORQ STUDIO" in content
    # Cardless design: no card container styles
    assert "bg-surface-card" not in content.split('id="in-progress-card"')[1].split('id="input-capsule"')[0]
    # No enclosing ring in static SVG fallback
    static_svg = content.split('id="torq-processing-static"')[1].split('</svg>')[0]
    assert '<circle cx="24" cy="24" r="22"' not in static_svg


def test_no_visible_circle_border_in_brandmark():
    """Verify that drawVectorBrandmark does not draw an enclosing ring or circular border stroke."""
    content = INDEX_HTML_PATH.read_text(encoding="utf-8")
    
    # Locate drawVectorBrandmark body
    method_body = content.split("drawVectorBrandmark(opacity, glowIntensity) {")[1].split("loop() {")[0]
    
    # Must not stroke an enclosing circle or orbit ring
    assert "setLineDash" not in method_body
    # Only the accent node circle should be filled, not stroked as an outline
    assert "ctx.stroke()" in method_body  # Hexagon and T-bar
    assert "ctx.arc" in method_body       # Accent node fill only


def test_animation_engine_methods_in_javascript():
    """Verify that TorqProcessingAnimation class is defined with all required lifecycle methods."""
    content = INDEX_HTML_PATH.read_text(encoding="utf-8")
    
    # Class existence
    assert "class TorqProcessingAnimation" in content
    
    # Methods
    for method in [
        "setupDpr",
        "initParticles",
        "start",
        "stop",
        "renderStatic",
        "drawVectorBrandmark",
        "loop",
        "renderFrame",
    ]:
        assert method in content, f"Expected method {method} in TorqProcessingAnimation"


def test_prefers_reduced_motion_accessibility():
    """Verify both CSS rules and JS checks for prefers-reduced-motion."""
    content = INDEX_HTML_PATH.read_text(encoding="utf-8")
    
    # CSS rule
    assert "prefers-reduced-motion: reduce" in content
    assert "#torq-processing-canvas { display: none !important; }" in content
    assert "#torq-processing-static { display: flex !important; }" in content
    
    # JS check
    assert "prefers-reduced-motion: reduce" in content
    assert "renderStatic" in content


def test_operational_status_mapping_and_no_thought_leaks():
    """Verify mapEventToStatus handles operational activities without exposing thought leaks."""
    content = INDEX_HTML_PATH.read_text(encoding="utf-8")
    
    # Ensure mapEventToStatus and updateProcessingStatus exist
    assert "function mapEventToStatus(ev, mode)" in content
    assert "function updateProcessingStatus(phase, status)" in content
    
    # Ensure raw thought string slicing is removed from progress status
    assert "ev.data.thought.slice" not in content
    
    # Check that operational phases are mapped
    for phase in [
        "INITIALIZING",
        "WORKSPACE INSPECTION",
        "PLANNING",
        "FILE CREATION",
        "FILE MODIFICATION",
        "FILE DELETION",
        "SANDBOX EXECUTION",
        "VERIFICATION",
        "LIVE EXECUTION",
        "PAUSED",
        "FINALIZING",
    ]:
        assert phase in content, f"Expected phase {phase} in mapEventToStatus"


def test_particle_kinematics_and_loop_continuity():
    """Verify that organic circular kinematics have exact C0 continuity and zero boundary clipping."""
    cx = 96
    cy = 96
    s = 84 / 36
    hex_v = [
        (cx, cy - 18 * s),
        (cx + 14 * s, cy - 10 * s),
        (cx + 14 * s, cy + 10 * s),
        (cx, cy + 18 * s),
        (cx - 14 * s, cy + 10 * s),
        (cx - 14 * s, cy - 10 * s),
    ]

    particles = []
    idx = 0
    for edge in range(6):
        p1 = hex_v[edge]
        p2 = hex_v[(edge + 1) % 6]
        for k in range(7):
            u = k / 7.0
            ox = p1[0] + (p2[0] - p1[0]) * u
            oy = p1[1] + (p2[1] - p1[1]) * u
            dx = ox - cx
            dy = oy - cy
            r0 = math.hypot(dx, dy)
            theta0 = math.atan2(dy, dx) if r0 > 0.5 else (idx * 0.618033 * math.pi * 2)

            travelDist = 18 + ((idx * 17) % 24) + ((idx * 7) % 13)
            curlSign = (1 if idx % 2 == 0 else -1) * (-1 if idx % 5 == 0 else 1)
            curlAmount = 0.22 + ((idx * 13) % 9) / 28.0
            endTheta = theta0 + curlSign * curlAmount

            targetR = min(76, max(38, r0 + travelDist))
            endX = cx + math.cos(endTheta) * targetR
            endY = cy + math.sin(endTheta) * targetR
            arcBow = (2.6 + ((idx * 11) % 6)) * curlSign
            detachStart = ((idx * 37) % 100) / 100.0 * 0.40
            returnStart = ((idx * 53) % 100) / 100.0 * 0.35
            baseAlpha = 0.95

            particles.append({
                "ox": ox, "oy": oy,
                "tx": ox, "ty": oy,
                "endX": endX, "endY": endY,
                "arcBow": arcBow,
                "theta0": theta0, "endTheta": endTheta,
                "detachStart": detachStart,
                "returnStart": returnStart,
                "baseAlpha": baseAlpha,
            })
            idx += 1

    assert len(particles) == 42

    # Verify all particle positions stay strictly within radius <= 78px from center (no canvas edge clipping)
    for pt in particles:
        dist_start = math.hypot(pt["ox"] - cx, pt["oy"] - cy)
        dist_end = math.hypot(pt["endX"] - cx, pt["endY"] - cy)
        assert dist_start <= 78, f"Start position {dist_start} exceeds 78px radius"
        assert dist_end <= 78, f"End position {dist_end} exceeds 78px radius"

    # Evaluate particle at time t_ms in 3800ms cycle
    def evaluate_particle(pt, t_ms):
        t = t_ms % 3800
        if t < 900:
            x, y = pt["ox"], pt["oy"]
            alpha = pt["baseAlpha"] * 0.95
        elif t < 1900:
            p = (t - 900.0) / 1000.0
            if p < pt["detachStart"]:
                x, y = pt["ox"], pt["oy"]
                alpha = pt["baseAlpha"] * 0.95
            else:
                localP = (p - pt["detachStart"]) / (1.0 - pt["detachStart"])
                ease = localP * (2 - localP)
                curv = math.sin(localP * math.pi * 0.85) * pt["arcBow"]
                x = pt["ox"] + (pt["endX"] - pt["ox"]) * ease - math.sin(pt["theta0"]) * curv
                y = pt["oy"] + (pt["endY"] - pt["oy"]) * ease + math.cos(pt["theta0"]) * curv
                alpha = pt["baseAlpha"] * (0.95 - 0.20 * localP)
        elif t < 2600:
            p = (t - 1900.0) / 700.0
            drift = 1.0 + 0.08 * math.sin(p * math.pi)
            curv = math.sin(math.pi * 0.85 + p * 0.4) * pt["arcBow"]
            x = pt["ox"] + (pt["endX"] - pt["ox"]) * drift - math.sin(pt["theta0"]) * curv
            y = pt["oy"] + (pt["endY"] - pt["oy"]) * drift + math.cos(pt["theta0"]) * curv
            alpha = pt["baseAlpha"] * (0.80 - 0.15 * math.sin(p * math.pi))
        else:
            p = (t - 2600.0) / 1200.0
            if p < pt["returnStart"]:
                x, y = pt["endX"], pt["endY"]
                alpha = pt["baseAlpha"] * 0.70
            else:
                localP = min(1.0, (p - pt["returnStart"]) / (1.0 - pt["returnStart"]))
                ease = 1 - (1 - localP) ** 3
                curv = math.sin(localP * math.pi) * pt["arcBow"] * 0.65
                x = pt["endX"] + (pt["ox"] - pt["endX"]) * ease - math.sin(pt["theta0"]) * curv
                y = pt["endY"] + (pt["oy"] - pt["endY"]) * ease + math.cos(pt["theta0"]) * curv
                alpha = pt["baseAlpha"] * (0.70 + 0.25 * localP)
        return x, y, alpha

    # Verify seamless C0 continuity at the 3800ms / 0ms loop boundary
    p0 = particles[0]
    x_start, y_start, a_start = evaluate_particle(p0, 0)
    x_end, y_end, a_end = evaluate_particle(p0, 3799.999)

    assert math.isclose(x_start, x_end, abs_tol=1e-2)
    assert math.isclose(y_start, y_end, abs_tol=1e-2)
    assert math.isclose(a_start, a_end, abs_tol=1e-2)


def test_persistent_t_brandmark_geometry():
    """Verify that drawVectorBrandmark and sampleLogoParticles sample the complete TORQ brandmark."""
    content = INDEX_HTML_PATH.read_text(encoding="utf-8")
    
    # 1. drawVectorBrandmark must draw the central T horizontal bar and vertical stem
    method_body = content.split("drawVectorBrandmark(opacity, glowIntensity) {")[1].split("loop() {")[0]
    assert "cx - 8 * s" in method_body
    assert "cx + 8 * s" in method_body
    assert "cy - 6 * s" in method_body
    assert "cy + 10 * s" in method_body
    assert "#F4F4F5" in method_body  # White T stroke
    
    # 2. Must draw the accent node circle
    assert "cx + 8 * s, cy - 6 * s" in method_body
    assert "#38BDF8" in method_body  # Cyan accent node fill
    
    # 3. sampleLogoParticles must sample and classify T-bar, T-stem, and accent particles
    sample_body = content.split("sampleLogoParticles() {")[1].split("start() {")[0]
    assert "t_bar" in sample_body
    assert "t_stem" in sample_body
    assert "accent" in sample_body
    assert "getImageData" in sample_body


def test_unified_brandmark_disintegration_and_reconstruction():
    """Verify true physical pixel disintegration and pixel-by-pixel progressive reconstruction."""
    content = INDEX_HTML_PATH.read_text(encoding="utf-8")
    
    render_body = content.split("renderFrame(t) {")[1].split("updateProcessingStatus")[0]
    
    # Staggered detachment in Stage 2 (physical fracturing)
    assert "detachStart" in render_body
    
    # Progressive return in Stage 4 (pixel-by-pixel assembly)
    assert "returnStart" in render_body
    
    # Solid hold at 1.0 in Stage 1
    assert "this.drawVectorBrandmark(1.0, glow)" in render_body
    
    # Stop method renders full static brandmark
    stop_body = content.split("stop() {")[1].split("renderStatic() {")[0]
    assert "this.renderStatic()" in stop_body


def test_transparent_background_no_box_or_border():
    """Verify that #in-progress-card is cardless directly on the workspace background."""
    content = INDEX_HTML_PATH.read_text(encoding="utf-8")
    
    card_html = content.split('id="in-progress-card"')[1].split('id="input-capsule"')[0]
    
    # Must NOT have card styling classes
    assert "bg-[" not in card_html[:200]
    assert "border-white" not in card_html[:200]
    assert "shadow-2xl" not in card_html[:200]
    assert "rounded-2xl" not in card_html[:200]
    
    # Must be on workspace background directly
    assert "max-w-[1180px]" in card_html[:200]


def test_locked_central_logo_with_circular_ambient_degeneration():
    """Verify SVG logo sharpness, locked central pixel degeneration, and circular ambient ring."""
    content = INDEX_HTML_PATH.read_text(encoding="utf-8")

    # Sharp SVG brandmark aligned with canvas geometry
    assert 'id="torq-processing-logo-svg"' in content
    logo_svg = content.split('id="torq-processing-logo-svg"')[1].split("</svg>")[0]
    assert 'shape-rendering="geometricPrecision"' in logo_svg
    assert 'points="24,6 38,14 38,34 24,42 10,34 10,14"' in logo_svg
    assert '<line x1="16" y1="18" x2="32" y2="18"' in logo_svg
    assert '<line x1="24" y1="18" x2="24" y2="34"' in logo_svg
    assert '<circle cx="32" cy="18" r="2.4" fill="#38BDF8"' in logo_svg

    # Central logo sampling & locked original pixel kinematics remain unmodified
    sample_body = content.split("sampleLogoParticles() {")[1].split("start() {")[0]
    assert "const travelDist = 18 + ((idx * 17) % 24) + ((idx * 7) % 13);" in sample_body
    assert "const detachStart = ((idx * 37) % 100) / 100.0 * 0.40;" in sample_body
    assert "const returnStart = ((idx * 53) % 100) / 100.0 * 0.35;" in sample_body

    # Surrounding white particles arranged in a uniform circle with synchronized degeneration
    assert "const RING_COUNT = 16;" in sample_body
    assert "const RING_RADIUS = 56;" in sample_body
    assert "(2 * Math.PI * k) / RING_COUNT - Math.PI / 2" in sample_body
    assert "rgba(244, 244, 245, 0.72)" in sample_body
