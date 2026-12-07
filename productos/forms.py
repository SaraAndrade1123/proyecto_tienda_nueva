from io import BytesIO
from pathlib import Path

from django import forms
from django.core.files.uploadedfile import InMemoryUploadedFile, UploadedFile
from PIL import Image, ImageOps

from .models import Producto, Categoria

FOTO_MAX_MB = 15        # más que esto no se acepta ni para achicarla
FOTO_LADO = 1200          # la foto se guarda con máximo 1200 píxeles de lado
FOTO_LISTA_KB = 400       # una WebP de hasta 400 KB y 1200 px ya viene lista desde el navegador


def achicar_foto(archivo):
    # Devuelve la foto en WebP, con máximo FOTO_LADO píxeles de lado (pasa de unos 5 MB a unos 150 KB)
    archivo.seek(0)
    with Image.open(archivo) as original:
        # Si el navegador ya la achicó (WebP chiquita), no se vuelve a procesar: así se guarda más rápido
        if original.format == 'WEBP' and max(original.size) <= FOTO_LADO and archivo.size <= FOTO_LISTA_KB * 1024:
            archivo.seek(0)
            return archivo

        original.draft('RGB', (FOTO_LADO, FOTO_LADO))  # en JPG lee la foto ya reducida (mucho más rápido)
        foto = ImageOps.exif_transpose(original)      # endereza las fotos de celular
        foto.thumbnail((FOTO_LADO, FOTO_LADO), Image.Resampling.LANCZOS)
        transparente = foto.mode in ('RGBA', 'LA') or (foto.mode == 'P' and 'transparency' in foto.info)
        foto = foto.convert('RGBA' if transparente else 'RGB')
        salida = BytesIO()
        foto.save(salida, 'WEBP', quality=80, method=4)  # method 4: casi el mismo peso que 6 y unas 4 veces más rápido

    # Si la original ya era más liviana (y no era grande), se deja la original
    if salida.tell() >= archivo.size and max(original.size) <= FOTO_LADO:
        archivo.seek(0)
        return archivo

    salida.seek(0)
    nombre = Path(archivo.name).stem[:80] + '.webp'
    return InMemoryUploadedFile(salida, 'imagen', nombre, 'image/webp', salida.getbuffer().nbytes, None)


class ProductoForm(forms.ModelForm):

    class Meta:
        model = Producto

        fields = [
            'nombre',
            'precio_unitario',
            'cantidad',
            'unidad_medida',
            'categoria',
            'existencias',
            'imagen',
            'descripcion',
        ]

        widgets = {
            'nombre': forms.TextInput(
                attrs={
                    'placeholder': 'Ej: Leche entera'
                }
            ),

            'precio_unitario': forms.NumberInput(
                attrs={
                    'placeholder': 'Ej: 45000'
                }
            ),

            'cantidad': forms.NumberInput(
                attrs={
                    'placeholder': 'Ej: 1, 10, 500...'
                }
            ),

            'existencias': forms.NumberInput(
                attrs={
                    'placeholder': 'Ej: 20'
                }
            ),

            'descripcion': forms.Textarea(
                attrs={
                    'rows': 4,
                    'placeholder': (
                        'Describe el producto: origen, '
                        'características, usos...'
                    ),
                }
            ),
        }


    def clean_imagen(self):
        foto = self.cleaned_data.get('imagen')
        # Solo se revisa una foto nueva (la que ya estaba guardada o quitar la foto pasan igual)
        if not isinstance(foto, UploadedFile):
            return foto
        if foto.size > FOTO_MAX_MB * 1024 * 1024:
            raise forms.ValidationError(f'La foto no puede pasar de {FOTO_MAX_MB} MB.')
        try:
            return achicar_foto(foto)
        except (OSError, ValueError, Image.DecompressionBombError):
            raise forms.ValidationError('No se pudo leer la foto. Prueba con otra en JPG, PNG o WEBP.')


class CategoriaForm(forms.ModelForm):
    class Meta:
        model = Categoria
        fields = ['nombre']
        widgets = {
            'nombre': forms.TextInput(attrs={
                'placeholder': 'Ej: Lácteos',
                'autocomplete': 'off'
            })
        }

    def clean_nombre(self):
        nombre = self.cleaned_data['nombre'].strip()

        if not nombre:
            raise forms.ValidationError(
                'El nombre de la categoría es obligatorio.'
            )

        categorias = Categoria.objects.filter(nombre__iexact=nombre)

        if self.instance.pk:
            categorias = categorias.exclude(pk=self.instance.pk)

        if categorias.exists():
            raise forms.ValidationError(
                'Ya existe una categoría con ese nombre.'
            )

        return nombre