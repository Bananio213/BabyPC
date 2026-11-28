from enum import IntFlag

import comtypes.gen._00020430_0000_0000_C000_000000000046_0_2_0 as __wrapper_module__
from comtypes.gen._00020430_0000_0000_C000_000000000046_0_2_0 import (
    dispid, OLE_YSIZE_CONTAINER, VARIANT_BOOL, BSTR, Default,
    OLE_XPOS_PIXELS, DISPPROPERTY, DISPPARAMS, OLE_XSIZE_PIXELS,
    Color, Picture, IUnknown, HRESULT, IFont, FONTUNDERSCORE,
    FONTSIZE, Unchecked, IEnumVARIANT, OLE_XSIZE_HIMETRIC,
    OLE_YPOS_HIMETRIC, CoClass, OLE_HANDLE, OLE_YSIZE_PIXELS,
    OLE_XSIZE_CONTAINER, FONTNAME, Gray, OLE_OPTEXCLUSIVE, StdFont,
    OLE_CANCELBOOL, FontEvents, IFontEventsDisp, COMMETHOD,
    FONTSTRIKETHROUGH, Font, OLE_XPOS_CONTAINER, OLE_YPOS_PIXELS,
    EXCEPINFO, IPicture, DISPMETHOD, IFontDisp, _lcid, Monochrome,
    Library, _check_version, Checked, OLE_XPOS_HIMETRIC,
    OLE_YSIZE_HIMETRIC, OLE_COLOR, IPictureDisp, IDispatch,
    OLE_YPOS_CONTAINER, GUID, typelib_path, FONTITALIC, StdPicture,
    FONTBOLD, VgaColor, OLE_ENABLEDEFAULTBOOL
)


class LoadPictureConstants(IntFlag):
    Default = 0
    Monochrome = 1
    VgaColor = 2
    Color = 4


class OLE_TRISTATE(IntFlag):
    Unchecked = 0
    Checked = 1
    Gray = 2


__all__ = [
    'OLE_CANCELBOOL', 'OLE_YSIZE_CONTAINER', 'FontEvents',
    'IFontEventsDisp', 'Default', 'FONTSTRIKETHROUGH', 'Font',
    'OLE_XPOS_PIXELS', 'OLE_XPOS_CONTAINER', 'OLE_YPOS_PIXELS',
    'IPicture', 'OLE_XSIZE_PIXELS', 'IFontDisp', 'Monochrome',
    'LoadPictureConstants', 'OLE_TRISTATE', 'Library', 'Color',
    'Picture', 'IFont', 'FONTUNDERSCORE', 'Checked', 'Unchecked',
    'OLE_YSIZE_HIMETRIC', 'OLE_COLOR', 'OLE_XPOS_HIMETRIC',
    'FONTSIZE', 'IPictureDisp', 'OLE_YPOS_CONTAINER',
    'OLE_XSIZE_HIMETRIC', 'OLE_YPOS_HIMETRIC', 'OLE_HANDLE',
    'OLE_YSIZE_PIXELS', 'OLE_XSIZE_CONTAINER', 'typelib_path',
    'FONTNAME', 'Gray', 'OLE_OPTEXCLUSIVE', 'FONTITALIC',
    'StdPicture', 'FONTBOLD', 'StdFont', 'VgaColor',
    'OLE_ENABLEDEFAULTBOOL'
]

