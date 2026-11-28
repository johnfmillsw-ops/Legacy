(() => {
    "use strict";

    const data = document.getElementById("psychRadarData");
    const canvas = document.getElementById("psychBrain") ||
        document.getElementById("homeBrain");

    if (!canvas) return;

    const preview = canvas.id === "homeBrain";

    if (!preview && !data) return;

    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const groups = preview
        ? Array.from({length: 8}, (_, i) => ({
            key: `preview-${i}`,
            label: "",
            traits: Array.from({length: 5}, (_, k) => ({
                key: `preview-${i}-${k}`,
                label: ""
            }))
        }))
        : JSON.parse(data.textContent);
    const nodes = [
        { label: "Identity", p: [0, 0, 0], type: 0 }
    ];
    const edges = [];

    groups.forEach((group, i) => {
        const a = i * 2.399963;
        const y = 1 - 2 * (i + 0.5) / groups.length;
        const r = Math.sqrt(1 - y * y);

        const p = [
            r * Math.cos(a) * 0.72,
            y * 0.52 - 0.12,
            r * Math.sin(a) * 1.03
        ];

        const parent = nodes.length;

        nodes.push({
            label: group.label,
            key: group.key,
            p,
            type: 1,
            group: i
        });

        edges.push([0, parent]);

        group.traits.forEach((trait, j) => {
            const b = j * Math.PI * 2 / group.traits.length;

            edges.push([parent, nodes.length]);

            nodes.push({
                label: trait.label,
                key: trait.key,
                score: trait.score,
                type: 2,
                group: i,
                p: [
                    p[0] * 1.18 + 0.19 * Math.cos(b),
                    p[1] * 1.13 + 0.16 * Math.sin(b),
                    p[2] * 1.14 + 0.13 * Math.sin(b + a)
                ]
            });
        });
    });

    // Replaceable anatomical geometry.
    // These calculations affect visualization only.

    const gauss = (x, m, s) =>
        Math.exp(-Math.pow((x - m) / s, 2));

    function cortex(t, p, side) {
        const u = Math.cos(t);
        const s = Math.sin(t);
        const width = s * (
            0.99 +
            0.12 * gauss(u, 0.3, 0.5) -
            0.12 * gauss(u, -0.95, 0.3)
        );

        const x = width * Math.sin(p) * (
            preview
                ? 0.94 + 0.18 * gauss(u, 0.55, 0.45)
                       - 0.09 * gauss(u, -0.75, 0.35)
                : 1
        );
        const y = -s * Math.cos(p);
        const crown = preview
            ? (y < 0
                ? 1.10 + 0.12 * gauss(u, 0.35, 0.55)
                : 0.59 + 0.13 * gauss(u, 0.45, 0.40))
            : (y < 0 ? 1.02 : 0.66);

        const fold =
            0.034 * Math.sin(31 * t + 4 * Math.sin(6 * p)) +
            0.027 * Math.sin(24 * p + 4 * Math.sin(8 * t)) +
            0.017 * Math.sin(48 * t - 11 * p);

        const fissure = preview
            ? 0.047 + 0.035 * gauss(u, 0.1, 0.6)
            : 0.032 + 0.025 * gauss(u, 0.1, 0.6);

        const temporal =
            0.19 * gauss(u, 0.18, 0.55) *
            Math.pow(Math.sin(p), 3) *
            Math.max(0, -Math.cos(p));

        const frontal = 0.14 * gauss(u, 0.66, 0.4);

        return [
            side * (fissure + x * (1 + fold)),
            y * crown * (1 + fold) - 0.15
                + frontal + temporal
                - (preview
                    ? 0.13 * gauss(u, -0.28, 0.27)
                        * Math.max(0, y)
                    : 0),
            1.47 * u + (preview
                ? 0.10 * gauss(u, 0.65, 0.40)
                : 0)
        ];
    }

    const faces = [];
    const curves = [];

    function mesh(fn, nu, nv) {
        const grid = [];

        for (let i = 0; i <= nu; i++) {
            const row = [];

            for (let j = 0; j <= nv; j++) {
                row.push(fn(i / nu, j / nv));
            }

            grid.push(row);
        }

        for (let i = 0; i < nu; i++) {
            for (let j = 0; j < nv; j++) {
                faces.push([
                    grid[i][j],
                    grid[i + 1][j],
                    grid[i + 1][j + 1],
                    grid[i][j + 1]
                ]);
            }
        }
    }

    for (const side of [-1, 1]) {
        mesh(
            (u, v) => cortex(
                0.015 + u * (Math.PI - 0.03),
                v * Math.PI,
                side
            ),
            40,
            28
        );

        for (let k = 0; k < 24; k++) {
            const points = [];

            for (let j = 0; j <= 100; j++) {
                const t = 0.15 + 2.84 * j / 100;
                const p =
                    (k + 0.5) * Math.PI / 24 +
                    0.044 * Math.sin(23 * t + k * 0.7) +
                    0.027 * Math.sin(39 * t + k);

                points.push(cortex(
                    t,
                    Math.max(0.01, Math.min(Math.PI - 0.01, p)),
                    side
                ));
            }

            curves.push({ points, alpha: 0.22 });
        }

        for (let k = 0; k < 15; k++) {
            const points = [];

            for (let j = 0; j <= 80; j++) {
                const p = 0.05 + 3.04 * j / 80;
                const t =
                    0.22 + k * 2.68 / 14 +
                    0.04 * Math.sin(19 * p + k);

                points.push(cortex(t, p, side));
            }

            curves.push({ points, alpha: 0.09 });
        }
    }

    function cerebellum(t, p) {
        const r = 1 + 0.025 * Math.sin(t * 43);

        return [
            (preview ? 0.57 : 0.64) * Math.sin(t) * Math.cos(p) * r,
            (preview ? 0.57 : 0.48) + 0.37 * Math.cos(t) * r,
            (preview ? -0.98 : -0.85) + 0.54 * Math.sin(t) * Math.sin(p) * r
        ];
    }

    mesh(
        (u, v) => cerebellum(u * Math.PI, v * Math.PI * 2),
        24,
        28
    );

    for (let i = 1; i < 27; i++) {
        const points = [];

        for (let j = 0; j <= 80; j++) {
            points.push(cerebellum(
                i * Math.PI / 27,
                j * Math.PI * 2 / 80
            ));
        }

        curves.push({ points, alpha: 0.23 });
    }

    function stem(t, p) {
        const r = 0.19 - 0.06 * t + 0.025 * Math.sin(t * Math.PI);

        return [
            r * Math.cos(p),
            0.48 + (preview ? 0.51 : 0.72) * t,
            -0.32 + 0.21 * t + r * 0.8 * Math.sin(p)
        ];
    }

    mesh((u, v) => stem(u, v * Math.PI * 2), 12, 18);

    for (let i = 0; i < 8; i++) {
        const points = [];

        for (let j = 0; j <= 30; j++) {
            points.push(stem(j / 30, i * Math.PI / 4));
        }

        curves.push({ points, alpha: 0.2 });
    }

    let rx = -0.12;
    let ry = 1.03;
    let zoom = 1;
    let selected = 0;
    let shell = true;
    let auto = !matchMedia("(prefers-reduced-motion: reduce)").matches;
    let visible = true;
    let W = 600;
    let H = 440;
    let projected = [];
    let travel = 0;

    const pointers = new Map();

    function project(p) {
        const [x, y, z] = p;

        const X = x * Math.cos(ry) + z * Math.sin(ry);
        let Z = -x * Math.sin(ry) + z * Math.cos(ry);
        const Y = y * Math.cos(rx) - Z * Math.sin(rx);

        Z = y * Math.sin(rx) + Z * Math.cos(rx);

        const s = 6 / (6 - Z);
        const scale = Math.min(W * 0.29, H * 0.31) * zoom * (preview ? 1.08 : 1);

        return {
            x: W / 2 + X * s * scale,
            y: H * 0.46 + Y * s * scale,
            z: Z,
            s
        };
    }

    function line(points, color, width) {
        ctx.beginPath();

        points.forEach((p, i) => {
            if (i) ctx.lineTo(p.x, p.y);
            else ctx.moveTo(p.x, p.y);
        });

        ctx.strokeStyle = color;
        ctx.lineWidth = width;
        ctx.stroke();
    }

    function paintSurface(surface, front) {
        surface.forEach(face => {
            if ((face.z > 0) !== front) return;

            ctx.beginPath();

            face.points.forEach((p, i) => {
                if (i) ctx.lineTo(p.x, p.y);
                else ctx.moveTo(p.x, p.y);
            });

            ctx.closePath();
            ctx.fillStyle = front
                ? (preview ? "rgba(180,126,77,0.045)" : "rgba(197,171,133,0.035)")
                : (preview ? "rgba(180,126,77,0.018)" : "rgba(197,171,133,0.015)");

            ctx.fill();
        });

        curves.forEach(curve => {
            const points = curve.points.map(project);

            ctx.beginPath();

            for (let i = 1; i < points.length; i++) {
                const a = points[i - 1];
                const b = points[i];

                if (((a.z + b.z) / 2 > 0) !== front) continue;

                ctx.moveTo(a.x, a.y);
                ctx.lineTo(b.x, b.y);
            }

            ctx.strokeStyle =
                `rgba(${preview ? "201,151,99" : "211,187,150"},${curve.alpha * (front ? 1 : 0.4)})`;

            ctx.lineWidth = preview ? 1.05 : 0.8;
            ctx.stroke();
        });
    }

    function draw() {
        W = canvas.clientWidth;
        H = canvas.clientHeight;

        if (!W || !H) return;

        const dpr = Math.min(window.devicePixelRatio || 1, 1.75);

        if (
            canvas.width !== Math.round(W * dpr) ||
            canvas.height !== Math.round(H * dpr)
        ) {
            canvas.width = Math.round(W * dpr);
            canvas.height = Math.round(H * dpr);
        }

        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, W, H);

        const background = ctx.createRadialGradient(
            W / 2, H * 0.46, 0,
            W / 2, H * 0.46, Math.min(W, H) * 0.55
        );

        background.addColorStop(0, preview ? "#a66c3510" : "#c5ab8512");
        background.addColorStop(1, "#c5ab8500");

        ctx.fillStyle = background;
        ctx.fillRect(0, 0, W, H);

        const surface = shell ? faces.map(face => {
            const points = face.map(project);

            return {
                points,
                z: points.reduce((sum, p) => sum + p.z, 0) / 4
            };
        }).sort((a, b) => a.z - b.z) : [];

        if (shell) paintSurface(surface, false);

        projected = nodes.map((node, i) => ({
            ...project(node.p),
            i
        }));

        const activeGroup = nodes[selected].group;

        edges.forEach(([a, b]) => {
            const active = activeGroup !== undefined &&
                nodes[b].group === activeGroup;

            line(
                [projected[a], projected[b]],
                active ? "#f1ce9ac9" :
                    activeGroup !== undefined ? "#b79c6e20" : "#c5ab8575",
                active ? 1.7 : 1
            );
        });

        [...projected].sort((a, b) => a.z - b.z).forEach(p => {
            const node = nodes[p.i];
            const active = selected === p.i;
            const radius = (node.type === 0 ? 8 : node.type === 1 ? 5 : 3) * p.s;

            ctx.globalAlpha =
                activeGroup !== undefined &&
                node.group !== activeGroup &&
                node.type !== 0 ? 0.22 : 1;

            const glow = ctx.createRadialGradient(
                p.x, p.y, 0,
                p.x, p.y, radius * 5
            );

            glow.addColorStop(0, preview ? (active ? "#dba66b66" : "#b7804038") : (active ? "#ffe2b2bb" : "#d6b48166"));
            glow.addColorStop(1, "#d6b48100");

            ctx.fillStyle = glow;
            ctx.beginPath();
            ctx.arc(p.x, p.y, radius * 5, 0, Math.PI * 2);
            ctx.fill();

            ctx.fillStyle = preview ? (active ? "#edc18c" : "#c99358") : (active ? "#fff0d5" : "#e0bd89");
            ctx.beginPath();
            ctx.arc(p.x, p.y, radius, 0, Math.PI * 2);
            ctx.fill();

            ctx.globalAlpha = 1;
        });

        if (shell) paintSurface(surface, true);

        if (preview) return;

        const labels = [];

        [...projected].sort((a, b) => b.z - a.z).forEach(p => {
            const node = nodes[p.i];
            const active = selected === p.i;

            if (node.type === 0) return;
            if (!active && node.type === 2 && node.group !== activeGroup) return;
            if (!active && activeGroup !== undefined && node.group !== activeGroup) return;

            ctx.font = `${active ? 600 : 400} 11px system-ui`;

            const width = ctx.measureText(node.label).width + 10;
            const x = Math.max(
                width / 2 + 3,
                Math.min(W - width / 2 - 3, p.x)
            );

            let y = p.y - 15;

            for (let k = 0; k < 6; k++) {
                if (!labels.some(label =>
                    Math.abs(label.y - y) < 18 &&
                    Math.abs(label.x - x) < (label.width + width) / 2
                )) break;

                y -= 19;
            }

            y = Math.max(10, y);

            labels.push({ x, y, width });

            line(
                [{ x: p.x, y: p.y }, { x, y: y + 6 }],
                "#c5ab8560",
                0.7
            );

            ctx.fillStyle = "#101214dc";
            ctx.fillRect(x - width / 2, y - 8, width, 16);

            ctx.fillStyle = active ? "#ffe1b2" : "#d9cbb5";
            ctx.textAlign = "center";
            ctx.textBaseline = "middle";
            ctx.fillText(node.label, x, y);
        });
    }

    function setRotation(value) {
        auto = value;

        const button = document.getElementById("psychBrainRotate");

        if (button) {
            button.textContent = auto ? "Pause rotation" : "Auto rotate";
        }
    }

    function select(index) {
        selected = index;
        setRotation(false);

        const node = nodes[index];

        canvas.dispatchEvent(new CustomEvent("legacy:brain-select", {
            bubbles: true,
            detail: {
                type: node.type,
                key: node.key,
                groupKey: groups[node.group]?.key
            }
        }));

        draw();
    }

    canvas.addEventListener("legacy:brain-sync", event => {
        const key = event.detail?.key;

        const index = key == null ? 0 :
            nodes.findIndex(node => node.key === key);

        if (index >= 0) {
            selected = index;
            draw();
        }
    });

    if (!preview) {
    canvas.addEventListener("pointerdown", event => {
        if (!pointers.size) travel = 0;

        pointers.set(event.pointerId, {
            x: event.clientX,
            y: event.clientY
        });

        canvas.setPointerCapture(event.pointerId);
        setRotation(false);
        canvas.style.cursor = "grabbing";
    });

    canvas.addEventListener("pointermove", event => {
        const previous = pointers.get(event.pointerId);

        if (!previous) return;

        const dx = event.clientX - previous.x;
        const dy = event.clientY - previous.y;

        travel += Math.hypot(dx, dy);

        if (pointers.size === 2) {
            const other = [...pointers.entries()]
                .find(([id]) => id !== event.pointerId)[1];

            const before = Math.hypot(
                previous.x - other.x,
                previous.y - other.y
            );

            const after = Math.hypot(
                event.clientX - other.x,
                event.clientY - other.y
            );

            if (before > 0) {
                zoom = Math.max(0.6, Math.min(2.1, zoom * after / before));
            }

            travel = 10;
        } else {
            ry += dx * 0.009;
            rx += dy * 0.009;
        }

        pointers.set(event.pointerId, {
            x: event.clientX,
            y: event.clientY
        });

        draw();
    });

    canvas.addEventListener("pointerup", event => {
        if (travel < 5 && pointers.size === 1) {
            const bounds = canvas.getBoundingClientRect();
            const activeGroup = nodes[selected].group;

            const hit = projected
                .filter(p => {
                    const node = nodes[p.i];

                    return node.type !== 2 ||
                        node.group === activeGroup;
                })
                .map(p => ({
                    ...p,
                    distance: Math.hypot(
                        p.x - event.clientX + bounds.left,
                        p.y - event.clientY + bounds.top
                    )
                }))
                .filter(p => p.distance < 19)
                .sort((a, b) => a.distance - b.distance || b.z - a.z)[0];

            if (hit) select(hit.i);
        }

        pointers.delete(event.pointerId);
        canvas.style.cursor = "grab";
    });

    canvas.addEventListener("pointercancel", event => {
        pointers.delete(event.pointerId);
        canvas.style.cursor = "grab";
    });

    canvas.addEventListener("wheel", event => {
        event.preventDefault();

        zoom = Math.max(
            0.6,
            Math.min(2.1, zoom * Math.exp(-event.deltaY * 0.001))
        );

        draw();
    }, { passive: false });

    }

    function bind(id, action) {
        const button = document.getElementById(id);
        if (button) button.addEventListener("click", action);
    }

    bind("psychBrainReset", () => {
        rx = -0.12;
        ry = 1.03;
        zoom = 1;
        select(0);
    });

    bind("psychBrainPlus", () => {
        zoom = Math.min(2.1, zoom * 1.15);
        draw();
    });

    bind("psychBrainMinus", () => {
        zoom = Math.max(0.6, zoom / 1.15);
        draw();
    });

    bind("psychBrainRotate", () => setRotation(!auto));

    bind("psychBrainShell", event => {
        shell = !shell;
        event.currentTarget.textContent =
            shell ? "Hide anatomy" : "Show anatomy";
        draw();
    });

    if ("IntersectionObserver" in window) {
        new IntersectionObserver(entries => {
            visible = entries[0].isIntersecting;
        }).observe(canvas);
    }

    if ("ResizeObserver" in window) {
        new ResizeObserver(draw).observe(canvas);
    } else {
        window.addEventListener("resize", draw);
    }

    let last = 0;

    function animate(time) {
        if (auto && visible && !document.hidden && time - last > 45) {
            ry += 0.009;
            draw();
            last = time;
        }

        requestAnimationFrame(animate);
    }

    setRotation(auto);
    draw();
    requestAnimationFrame(animate);

    canvas.dispatchEvent(new CustomEvent("legacy:brain-ready", {
        bubbles: true
    }));
})();
