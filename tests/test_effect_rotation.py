"""BF quaternion runtime regressions; golden outputs from original x86 code."""
from types import SimpleNamespace as NS
import math
import unittest
from test_fxb_blocks import fx
from sr_impex.utilities import effect_rotation as rotation


def curve(points, interpolation=0):
    return NS(entries=[NS(frame=t,data=v) for t,v in points], track_dim=0,
              track_mode=2,length=1.,interpolation_type=interpolation,
              quaternion_keys=True,control_points=[])


class RotationTests(unittest.TestCase):
    def test_original_bf_machine_code_golden(self):
        # 10E23F10; foundationr.dll SHA256 825c34b9...4a47ab6d.
        # Key lookup was supplied at .05/.95; the interpolation body was original.
        a=rotation.from_euler((0,0,0));b=rotation.from_euler((0,0,math.pi/2))
        for time,expected in ((.1,(.9969173073768616,0,0,.07845909148454666)),
                              (.3,(.972369909286499,0,0,.23344536125659943)),
                              (.65,(.8724960088729858,0,0,.48862120509147644))):
            result=rotation.interpolate(a,b,time)
            self.assertLess(max(abs(x-y) for x,y in zip(result,expected)),1e-7)

    def test_native_addressed_time_not_segment_fraction_and_bezier_selector_ignored(self):
        points=[(.2,(0,0,0)),(.8,(0,0,math.pi/2))]
        expected=rotation.interpolate(rotation.from_euler(points[0][1]),rotation.from_euler(points[1][1]),.3)
        self.assertEqual(rotation.sample(curve(points),.3),expected)
        self.assertEqual(rotation.sample(curve(points,1),.3),expected)
        self.assertEqual(rotation.sample(curve(points),0.),rotation.from_euler(points[0][1]))
        self.assertEqual(rotation.sample(curve(points),1.),rotation.from_euler(points[1][1]))
        self.assertEqual(rotation.sample(curve(points),.2),rotation.from_euler(points[0][1]))
        self.assertEqual(rotation.sample(curve(points),.8),
                         rotation.interpolate(rotation.from_euler(points[0][1]),rotation.from_euler(points[1][1]),.8))

    def test_loop_addressing_and_single_key(self):
        value=curve([(0.,(0,0,0)),(1.,(0,0,1))]);value.track_mode=0
        self.assertEqual(rotation.sample(value,1.25),rotation.sample(value,.25))
        self.assertEqual(rotation.sample(curve([(.7,(.3,-.5,.8))]),20),rotation.from_euler((.3,-.5,.8)))

    def test_reverse_track_fold_and_column_basis(self):
        x=rotation.from_euler((math.pi/2,0,0));y=rotation.from_euler((0,math.pi/2,0))
        rows=rotation.matrix_rows(rotation.multiply(y,x))
        direction=tuple(row[2] for row in rows)
        for value,expected in zip(direction,(-1,0,0)):self.assertAlmostEqual(value,expected)

    def test_antipodal_singularity_is_not_sent_to_blender(self):
        with self.assertRaisesRegex(ValueError,'singularity'):
            rotation.interpolate((1.,0,0,0),(-1.,0,0,0),.5)


if __name__=='__main__':unittest.main()
