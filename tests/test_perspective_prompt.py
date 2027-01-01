"""方向框在右侧发生倾斜时仍需四边都成立。"""
from unittest import TestCase

import numpy as np
from stronghold.live.placement import cv2, facing_prompt


class PerspectiveTest(TestCase):
    def test_two_right_side_diamonds(self):
        for corners, center in (
            ([(701,423),(883,249),(1132,423),(959,640)], (916,444)),
            ([(533,350),(723,189),(945,350),(759,547)], (739,368)),
        ):
            frame = np.zeros((720,1152,3), dtype=np.uint8)
            points = np.array(corners, dtype=np.int32)
            cv2.polylines(frame,[points],False,(255,255,255),2)
            self.assertIsNone(facing_prompt(frame))
            cv2.polylines(frame,[points],True,(255,255,255),2)
            observed = facing_prompt(frame)
            self.assertIsNotNone(observed)
            self.assertLessEqual(max(abs(i-j) for i,j in zip(center,observed)),4)
