"""FreeCAD: mesh both case halves of assembly.FCStd in the current folder."""
import FreeCAD
import MeshPart

doc = FreeCAD.openDocument('assembly.FCStd')
for link, name in (('Link', 'bot'), ('Link001', 'top')):
    MeshPart.meshFromShape(Shape=doc.getObject(link).Shape, LinearDeflection=0.03, AngularDeflection=0.2).write(f'{name}.stl')
