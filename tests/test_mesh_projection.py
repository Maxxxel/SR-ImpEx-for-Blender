"""Projection anchors follow verified transforms, including applied mesh scale."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
import numpy as np

spec=importlib.util.spec_from_file_location('mesh_projection_tests',
    Path(__file__).resolve().parents[1]/'sr_impex/utilities/mesh_projection.py')
projection=importlib.util.module_from_spec(spec);spec.loader.exec_module(projection)


def meshfile(positions,points=None,uvs=None):
    uvs=uvs or [(0.,0.),(1.,0.),(0.,1.),(1.,1.)]
    vertices=[NS(position=position,texture=uv) for position,uv in zip(positions,uvs)]
    return NS(meshes=[NS(mesh_data=[NS(vertices=vertices)])],
              some_points=[NS(x=p[0],y=p[1],z=p[2],w=1.) for p in (positions[:3] if points is None else points)])


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.positions=np.array([(-3.,0.,-2.),(5.,0.,-2.),(-3.,0.,6.),(5.,0.,6.)])
        self.source=meshfile(self.positions)

    def test_noop_preserves_exact_values(self):
        self.source.some_points[0].x=.123456789
        points=projection.transformed_points(self.source,meshfile(self.positions))
        self.assertEqual(points[0].x,.123456789)
        self.assertEqual(self.source.some_points[0].x,.123456789)

    def test_scale_rotation_translation_and_reordered_vertices(self):
        angle=.73
        rotation=np.array([[np.cos(angle),0,np.sin(angle)],[0,1,0],[-np.sin(angle),0,np.cos(angle)]])
        transformed=(self.positions*np.array([2.,3.,4.]))@rotation.T+np.array([7.,2.,-5.])
        generated=meshfile(transformed)
        generated.meshes[0].mesh_data[0].vertices.reverse()
        points=projection.transformed_points(self.source,generated)
        np.testing.assert_allclose([[p.x,p.y,p.z] for p in points],transformed[:3],atol=1e-9)
        self.assertTrue(all(p.w==1. for p in points))

    def test_planar_legacy_y_does_not_prevent_xz_resize(self):
        positions=self.positions.copy();positions[:,1]=.15
        source=meshfile(positions,points=self.positions[:3])
        transformed=positions*2
        points=projection.transformed_points(source,meshfile(transformed))
        np.testing.assert_allclose([[p.x,p.z] for p in points],transformed[:3][:,[0,2]],atol=1e-9)
        self.assertTrue(all(p.y==0 for p in points))

    def test_non_affine_or_ambiguous_uvs_do_not_invent_a_transform(self):
        changed=self.positions.copy();changed[3,0]+=3.
        self.assertIsNone(projection.transformed_points(self.source,meshfile(changed)))
        source=meshfile(self.positions,uvs=[(0.,0.)]*4)
        generated=meshfile(self.positions*2,uvs=[(0.,0.)]*4)
        self.assertIsNone(projection.transformed_points(source,generated))

    def test_three_dimensional_uniform_size(self):
        positions=np.vstack((self.positions,[[1.,2.,1.]]))
        uv=[(0.,0.),(1.,0.),(0.,1.),(1.,1.),(.3,.7)]
        source=meshfile(positions,uvs=uv)
        result=projection.transformed_points(source,meshfile(positions*1.7,uvs=uv))
        np.testing.assert_allclose([[p.x,p.y,p.z] for p in result],positions[:3]*1.7,atol=1e-9)


if __name__=='__main__':unittest.main()
