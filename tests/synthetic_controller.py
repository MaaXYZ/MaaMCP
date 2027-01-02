"""Synthetic controller: uses native CustomController with no real device."""

from maa.controller import CustomController


class ImageController(CustomController):
    def __init__(self, image):
        self.image = image
        self.points = []
        super().__init__()

    def connect(self):
        return True

    def request_uuid(self):
        return "maamcp-coordinate-test"

    def screencap(self):
        return self.image

    def touch_down(self, contact, x, y, pressure):
        self.points.append((x, y))
        return True

    def touch_up(self, contact):
        return True
