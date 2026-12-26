// machopo: what `build.py` has bindgen bind: EGL and OpenGL ES 3.2, their
// extensions, and ANGLE's own. Of the functions, those that were built.

#define EGL_EGLEXT_PROTOTYPES 1
#define GL_GLEXT_PROTOTYPES 1

#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl32.h>
#include <GLES2/gl2ext.h>
