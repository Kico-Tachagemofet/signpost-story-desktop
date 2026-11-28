"""Display calibration only. Pixel values never enter shared mechanical DTOs."""
from dataclasses import dataclass
import math
from .geometry import rounded


@dataclass(frozen=True)
class MapTransform:
    # world_u -> image pixel affine coefficients, with an explicit invertibility gate.
    a:float
    b:float
    c:float
    d:float
    tx:float
    ty:float

    def __post_init__(self):
        if not all(math.isfinite(v) for v in (self.a,self.b,self.c,self.d,self.tx,self.ty)):
            raise ValueError('NONFINITE_CALIBRATION')
        if abs(self.a*self.d-self.b*self.c)<1e-18:raise ValueError('SINGULAR_CALIBRATION')

    def world_to_pixel(self,x_u,y_u):
        return self.a*x_u+self.b*y_u+self.tx,self.c*x_u+self.d*y_u+self.ty

    def pixel_to_world(self,px,py):
        determinant=self.a*self.d-self.b*self.c;x,y=px-self.tx,py-self.ty
        return rounded((self.d*x-self.b*y)/determinant),rounded((-self.c*x+self.a*y)/determinant)

