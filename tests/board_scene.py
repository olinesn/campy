"""
A ChArUco board filmed by cameras of known places, drawn: for the tests of the board's coverage (campy/boardcoverage.py)
where a real calibration video can't go in the repo. The board is OpenCV's own picture of it, seen through each camera's
matrix; nothing here uses the code under test.
"""

import cv2
import numpy as np

BOARD = {"board_x": 14, "board_y": 9, "square_length": 20.0, "marker_length": 15.0, "marker_bits": 5, "dict_size": 1000}
TOML = "".join("{} = {}\n".format(k, v) for k, v in BOARD.items())
SIZE = (1024, 1280) # the rigs' (at half of it a marker's bits are 2 px, too few to read)
K = np.array([[960.0, 0, 640], [0, 960.0, 512], [0, 0, 1]])
PX = 3.0 # px per mm of the board's picture


def Picture(board=BOARD):
	d = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, "DICT_{0}X{0}_{1}".format(board["marker_bits"],
		board["dict_size"])))
	b = cv2.aruco.CharucoBoard((board["board_x"], board["board_y"]), board["square_length"], board["marker_length"], d)
	w, h = (int(round(board[k] * board["square_length"] * PX)) for k in ("board_x", "board_y"))
	return b.generateImage((w, h), marginSize=0)


def Turn(x, y=0.0, z=0.0):
	# The rotation by x, then y, then z degrees about those axes
	return cv2.Rodrigues(np.radians([0, 0, z]))[0] @ cv2.Rodrigues(np.radians([0, y, 0]))[0] @ \
		cv2.Rodrigues(np.radians([x, 0, 0]))[0]


def Film(picture, at, turn=(0, 0, 0), camera=None, board=BOARD, size=SIZE):
	"""
	The board's middle at `at` (mm), turned by turn (degrees), as camera (R, t; world to camera; default: at the origin,
	looking along z) sees it: a gray image, the room dark gray.
	"""
	R, t = camera or (np.eye(3), np.zeros(3))
	T = Turn(*turn)
	middle = np.array([board["board_x"], board["board_y"]]) * board["square_length"] / 2
	# The board's plane (x, y in mm from its corner) to the camera's pixels
	A = R @ T
	B = R @ (np.asarray(at, float) - T[:, 0] * middle[0] - T[:, 1] * middle[1]) + t
	H = K @ np.stack([A[:, 0], A[:, 1], B], 1)
	toMm = np.array([[1 / PX, 0, 0.5 / PX], [0, 1 / PX, 0.5 / PX], [0, 0, 1.0]])
	image = cv2.warpPerspective(picture, H @ toMm, size[::-1], flags=cv2.INTER_LINEAR, borderValue=40)
	return cv2.GaussianBlur(image, (3, 3), 0)


def Tour(n, z=(420, 640)):
	"""n places and turns of the board that cover a camera at the origin: every part of its picture, leaning each way."""
	out = []
	for i in range(n):
		a, d = 2.399963 * i, ((i + 0.5) / n) ** 0.5 # a sunflower's spiral: even over the picture
		depth = z[0] + (z[1] - z[0]) * ((i * 7) % n) / n
		out.append(((0.55 * depth * d * np.cos(a), 0.42 * depth * d * np.sin(a), depth), (38 * np.sin(1.7 * i),
			38 * np.cos(2.3 * i), 40 * np.sin(i))))
	return out


AWAY = (0.0, 0.0, -500.0) # behind the camera


def Empty(size=SIZE):
	return np.full(size, 40, np.uint8)
