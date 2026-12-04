/* A guest evdev observer. Attach its serial port to a host Unix socket.
 * Build with cc -O2 -Wall -o guest_key_ack guest_key_ack.c */
#define _DEFAULT_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <stdio.h>
#include <string.h>
#include <termios.h>
#include <unistd.h>

int main(int argc, char **argv)
{
    if (argc != 3) {
        fprintf(stderr, "usage: %s /dev/input/eventN /dev/ttyS1\n", argv[0]);
        return 2;
    }
    int keyboard = open(argv[1], O_RDONLY);
    int serial = open(argv[2], O_RDWR | O_NOCTTY);
    struct input_id id;
    struct termios tty;
    if (keyboard < 0 || serial < 0 || ioctl(keyboard, EVIOCGID, &id) < 0 ||
        tcgetattr(serial, &tty) < 0) {
        perror("open guest input/serial");
        return 1;
    }
    if (id.bustype != BUS_USB) {
        fprintf(stderr, "expected the USB keyboard event device\n");
        return 1;
    }
    cfmakeraw(&tty);
    cfsetspeed(&tty, B115200);
    if (tcsetattr(serial, TCSANOW, &tty) < 0) {
        perror("configure serial");
        return 1;
    }
    char start;
    do {
        if (read(serial, &start, 1) != 1) return 1;
    } while (start != '?');
    if (write(serial, "!", 1) != 1) return 1;
    for (;;) {
        struct input_event event;
        ssize_t n = read(keyboard, &event, sizeof(event));
        if (n < 0 && errno == EINTR) continue;
        if (n != sizeof(event)) return 1;
        if (event.type == EV_SYN && event.code == SYN_DROPPED) {
            fprintf(stderr, "evdev overflow\n");
            return 1;
        }
        if (event.type == EV_KEY && event.code == KEY_A &&
            (event.value == 0 || event.value == 1)) {
            char ack = event.value == 1 ? 'D' : 'U';
            if (write(serial, &ack, 1) != 1) return 1;
        }
    }
}
