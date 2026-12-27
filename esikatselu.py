"""Silmien esikatselu tietokoneella: kaksi pyöreää näyttöä ikkunassa.

Näppäimet: 1 lepo, 2 liike, 3 puhe, 4 aurinko, 5 lumi, 6 sade, 7 vitsi, 8 yö, 9 vika,
           A automaattinen esittely (oletus), S vaihtaa tyylin (oikea / robotti / hehku),
           V vaihtaa iiriksen värin, Esc sulkee.
"""
import pygame

from silmat import IRIS_COLORS, SIZE, Eyes

W, H = 700, 400
GAP = 80
X0 = (W - 2 * SIZE - GAP) // 2
Y0 = 70

KEYS = {pygame.K_1: "idle", pygame.K_2: "liike", pygame.K_3: "puhe", pygame.K_4: "aurinko",
        pygame.K_5: "lumi", pygame.K_6: "sade", pygame.K_7: "vitsi", pygame.K_8: "yo", pygame.K_9: "vika"}
NAMES = {"idle": "Odottaa", "liike": "Huomaa liikettä", "puhe": "Puhuu", "aurinko": "Sää: aurinko",
         "lumi": "Sää: lumi", "sade": "Sää: sade", "vitsi": "Vitsi", "yo": "Yö (23-5)", "vika": "Vika"}
DEMO = [("idle", 5), ("liike", 3), ("puhe", 4), ("lumi", 4), ("puhe", 3), ("vitsi", 4),
        ("idle", 3), ("aurinko", 4), ("sade", 4), ("yo", 9), ("vika", 3)]


def main():
    pygame.init()
    screen = pygame.display.set_mode((W, H))
    pygame.display.set_caption("Kallon silmät - esikatselu")
    font = pygame.font.SysFont("arial", 22)
    small = pygame.font.SysFont("arial", 16)
    clock = pygame.time.Clock()

    # pyöreä näyttö: kaikki ympyrän ulkopuolelta peitetään
    mask = pygame.Surface((SIZE, SIZE), pygame.SRCALPHA)
    mask.fill((25, 22, 20, 255))
    pygame.draw.circle(mask, (0, 0, 0, 0), (SIZE // 2, SIZE // 2), SIZE // 2)

    eyes = Eyes()
    demo, demo_i, demo_t = True, 0, 0.0
    eyes.set_state(DEMO[0][0])
    running = True
    while running:
        dt = clock.tick(30) / 1000
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT or (ev.type == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE):
                running = False
            elif ev.type == pygame.KEYDOWN and ev.key in KEYS:
                demo = False
                eyes.set_state(KEYS[ev.key])
            elif ev.type == pygame.KEYDOWN and ev.key == pygame.K_s:
                styles = ["oikea", "robotti", "hehku"]
                eyes.style = styles[(styles.index(eyes.style) + 1) % len(styles)]
            elif ev.type == pygame.KEYDOWN and ev.key == pygame.K_v:
                names = list(IRIS_COLORS)
                eyes.set_color(names[(names.index(eyes.color) + 1) % len(names)])
            elif ev.type == pygame.KEYDOWN and ev.key == pygame.K_a:
                demo, demo_i, demo_t = True, 0, 0.0
                eyes.set_state(DEMO[0][0])
        if demo:
            demo_t += dt
            if demo_t > DEMO[demo_i][1]:
                demo_i, demo_t = (demo_i + 1) % len(DEMO), 0.0
                eyes.set_state(DEMO[demo_i][0])

        eyes.update(dt)
        screen.fill((25, 22, 20))
        for i in range(2):
            surf = pygame.surfarray.make_surface(eyes.render(i).swapaxes(0, 1))
            x = X0 + i * (SIZE + GAP)
            screen.blit(surf, (x, Y0))
            screen.blit(mask, (x, Y0))
        label = NAMES.get(eyes.state, eyes.state) + ("   (esittely)" if demo else "")
        label += f"   [{eyes.style}" + (f", {eyes.color}]" if eyes.style == "oikea" else "]")
        screen.blit(font.render(label, True, (230, 200, 190)), (20, 20))
        help_text = "1 lepo  2 liike  3 puhe  4 aurinko  5 lumi  6 sade  7 vitsi  8 yö  9 vika  A esittely  S tyyli  V väri"
        screen.blit(small.render(help_text, True, (150, 140, 135)), (20, H - 32))
        pygame.display.flip()
    pygame.quit()


if __name__ == "__main__":
    main()
