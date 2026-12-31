// What is written over the picture. The bot draws the pieces, in the same type and
// colours as everything else it posts, and this puts them where they belong at a moment.
const FEED_MS = 5500, SLIDE_MS = 160;

export async function pieces(hud) {
  const open = async (at) => {
    if (typeof at === "string" && at.startsWith("data:")) return createImageBitmap(await (await fetch(at)).blob());
    if (Array.isArray(at)) return Promise.all(at.map(open));
    if (at && typeof at === "object") {
      return Object.fromEntries(await Promise.all(Object.entries(at).map(async ([k, v]) => [k, await open(v)])));
    }
    return at;
  };
  return open(hud);
}

export class Hud {
  constructor(context, hud, width, height) {
    Object.assign(this, { c: context, is: hud, width, height });
  }

  write(text, x, y, glyphs, anchor = .5) {
    const shapes = [...text].map((letter) => glyphs[letter]).filter(Boolean);
    let at = x - shapes.reduce((sum, s) => sum + s.width, 0) * anchor;
    for (const shape of shapes) {
      this.c.drawImage(shape, Math.round(at), Math.round(y - shape.height / 2));
      at += shape.width;
    }
  }

  // t: ms in the round; who: whose eyes; players: [{i, x, y, yaw}] in the game's units
  draw({ t, who, players, over, health, scoped }) {
    const { c, is, width } = this, middle = width / 2;
    const beats = is.beats.filter((b) => b.t <= t), fallen = beats.length ? beats[beats.length - 1].fallen : [];
    if (!scoped) this.#cross();
    c.drawImage(over ? is.scoreAfter : is.score, middle - is.score.width / 2, 0);
    is.players.forEach((p) => c.drawImage(fallen.includes(p.i) ? p.gone : p.face, p.x, p.y));
    this.#clock(t, beats, middle);
    this.#map(players, who);
    let y = is.feedAt;
    for (const beat of beats.filter((b) => b.row && t - b.t < FEED_MS).slice(-5)) {
      const age = t - beat.t, x = width - 16 - beat.row.width;
      c.globalAlpha = Math.min(1, age / SLIDE_MS, (FEED_MS - age) / 400);
      c.drawImage(beat.row, x + 24 * (1 - Math.min(1, age / SLIDE_MS)), y);
      c.globalAlpha = 1;
      y += beat.row.height + 5;
    }
    const plate = is.plates[who];
    if (plate && !over) c.drawImage(plate, 16, this.height - 16 - plate.height);
    if (health && !over) this.write(`${health[0]}`, middle, this.height - 58, is.digits);
    if (is.note) c.drawImage(is.note, middle - is.note.width / 2, this.height - 12 - is.note.height);
    if (over) {
      c.globalAlpha = Math.min(1, over / 220);
      c.drawImage(is.result, middle - is.result.width / 2, 132);
      c.globalAlpha = 1;
    }
  }

  #cross() {
    const { c } = this, x = this.width / 2, y = this.height / 2;
    for (const [grow, colour] of [[1, "rgba(0,0,0,.6)"], [0, "#ece8e1"]]) {
      c.fillStyle = colour;
      for (const [dx, dy, w, h] of [[-9, -1, 6, 2], [3, -1, 6, 2], [-1, -9, 2, 6], [-1, 3, 2, 6]]) {
        c.fillRect(x + dx - grow, y + dy - grow, w + 2 * grow, h + 2 * grow);
      }
    }
  }

  #clock(t, beats, middle) {
    const { is } = this, last = Math.min(t, is.end);
    const plant = beats.find((b) => b.kind === "plant"), defuse = beats.find((b) => b.kind === "defuse");
    const y = is.clockAt;
    if (!plant) {
      const left = Math.max(0, Math.ceil((t < 0 ? -t : is.roundMs - last) / 1000));
      this.write(`${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`, middle, y, is.digits);
      return;
    }
    const left = String(Math.max(0, Math.ceil((plant.t + is.spikeMs - last) / 1000)));
    const spike = defuse ? is.spikeOff : is.spike;
    if (defuse) { this.c.drawImage(spike, middle - spike.width / 2, y - spike.height / 2); return; }
    this.c.drawImage(spike, middle - spike.width - 3, y - spike.height / 2);
    this.write(left, middle + 3, y, is.digits, 0);
  }

  #map(players, who) {
    const { c, is } = this, m = is.map, [across, x0, down, y0] = m.at;
    c.save();
    c.translate(m.left, m.top);
    c.drawImage(m.image, 0, 0);
    c.beginPath();
    c.rect(0, 0, m.size, m.size);
    c.clip();
    for (const p of [...players].sort((a, b) => (a.i === who) - (b.i === who))) {
      const own = p.i === who, size = own ? 8 : 6;
      c.save();
      c.translate(p.y * across + x0, p.x * down + y0);
      c.rotate(Math.atan2(Math.cos(p.yaw) * Math.sign(down), Math.sin(p.yaw) * Math.sign(across)));
      c.beginPath();
      c.moveTo(size * 1.75, 0);
      c.lineTo(size * .55, size * .85);
      c.arc(0, 0, size, .9, 2 * Math.PI - .9);
      c.lineTo(size * .55, -size * .85);
      c.closePath();
      c.lineWidth = own ? 4 : 3;
      c.strokeStyle = own ? "#ece8e1" : is.ground;
      c.stroke();
      c.fillStyle = is.players.find((q) => q.i === p.i)?.colour ?? "#fff";
      c.fill();
      c.restore();
    }
    c.restore();
  }
}
