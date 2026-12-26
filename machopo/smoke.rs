//! machopo: links what `build.py` packed, by the bindings packed with it, and
//! draws with it as machopo does: no window, WebGL's rules, a shader from its
//! source. A name given the prefix that the library itself still asks for
//! without fails here, and so does a system library missing from `link.txt`.
//!
//! On Linux the Vulkan driver is the system's (Mesa's lavapipe where there is
//! no GPU), on Windows WARP, which every Windows has, on macOS its Metal.

#[allow(dead_code, non_snake_case, non_camel_case_types, non_upper_case_globals)]
#[allow(clippy::all, unsafe_op_in_unsafe_fn)]
mod gl {
    include!(env!("MANGLE_BINDINGS"));
}

use std::ffi::{CStr, c_char, c_void};
use std::ptr::{null, null_mut};

const SIZE: i32 = 64;
const VERTEX: &CStr = c"#version 300 es
void main() {
    // The lower left half.
    vec2 at = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 2.0 - 1.0;
    gl_Position = vec4(at, 0.0, 1.0);
}";
const FRAGMENT: &CStr = c"#version 300 es
precision highp float;
out vec4 color;
void main() { color = vec4(0.0, 0.5, 1.0, 1.0); }";

fn main() {
    // On another thread and then on this one, as a GPU process may.
    std::thread::spawn(draw).join().expect("the other thread draws");
    draw();
}

fn draw() {
    // SAFETY: every pointer is to what outlives its call, and is as long as is said.
    unsafe {
        let platform = if cfg!(windows) {
            vec![
                gl::EGL_PLATFORM_ANGLE_TYPE_D3D11_ANGLE,
                gl::EGL_PLATFORM_ANGLE_DEVICE_TYPE_ANGLE,
                gl::EGL_PLATFORM_ANGLE_DEVICE_TYPE_D3D_WARP_ANGLE,
            ]
        } else if cfg!(target_os = "macos") {
            vec![gl::EGL_PLATFORM_ANGLE_TYPE_METAL_ANGLE]
        } else {
            vec![
                gl::EGL_PLATFORM_ANGLE_TYPE_VULKAN_ANGLE,
                gl::EGL_PLATFORM_ANGLE_NATIVE_PLATFORM_TYPE_ANGLE,
                gl::EGL_PLATFORM_SURFACELESS_MESA,
            ]
        };
        let mut attributes = vec![gl::EGL_PLATFORM_ANGLE_TYPE_ANGLE];
        attributes.extend(platform);
        attributes.push(gl::EGL_NONE);
        let attributes: Vec<gl::EGLAttrib> = attributes.into_iter().map(|a| a as gl::EGLAttrib).collect();
        let display = gl::eglGetPlatformDisplay(gl::EGL_PLATFORM_ANGLE_ANGLE, null_mut(), attributes.as_ptr());
        assert!(!display.is_null(), "no display: {:#x}", gl::eglGetError());
        let (mut major, mut minor) = (0, 0);
        assert_eq!(gl::eglInitialize(display, &mut major, &mut minor), 1, "eglInitialize: {:#x}", gl::eglGetError());

        let attributes = [
            gl::EGL_CONTEXT_CLIENT_VERSION,
            3,
            gl::EGL_CONTEXT_WEBGL_COMPATIBILITY_ANGLE,
            1,
            gl::EGL_CONTEXT_CLIENT_ARRAYS_ENABLED_ANGLE,
            0,
            gl::EGL_ROBUST_RESOURCE_INITIALIZATION_ANGLE,
            1,
            gl::EGL_NONE,
        ]
        .map(|a| a as gl::EGLint);
        let context = gl::eglCreateContext(display, null_mut(), null_mut(), attributes.as_ptr());
        assert!(!context.is_null(), "no context: {:#x}", gl::eglGetError());
        assert_eq!(gl::eglMakeCurrent(display, null_mut(), null_mut(), context), 1);
        let text = |name| CStr::from_ptr(gl::glGetString(name).cast::<c_char>()).to_string_lossy();
        println!("EGL {major}.{minor}, {}, on {}", text(gl::GL_VERSION), text(gl::GL_RENDERER));

        let (mut texture, mut framebuffer) = (0, 0);
        gl::glGenTextures(1, &mut texture);
        gl::glBindTexture(gl::GL_TEXTURE_2D, texture);
        gl::glTexStorage2D(gl::GL_TEXTURE_2D, 1, gl::GL_RGBA8, SIZE, SIZE);
        gl::glGenFramebuffers(1, &mut framebuffer);
        gl::glBindFramebuffer(gl::GL_FRAMEBUFFER, framebuffer);
        gl::glFramebufferTexture2D(gl::GL_FRAMEBUFFER, gl::GL_COLOR_ATTACHMENT0, gl::GL_TEXTURE_2D, texture, 0);
        assert_eq!(gl::glCheckFramebufferStatus(gl::GL_FRAMEBUFFER), gl::GL_FRAMEBUFFER_COMPLETE);

        let program = gl::glCreateProgram();
        for (kind, source) in [(gl::GL_VERTEX_SHADER, VERTEX), (gl::GL_FRAGMENT_SHADER, FRAGMENT)] {
            let shader = gl::glCreateShader(kind);
            gl::glShaderSource(shader, 1, &source.as_ptr(), null());
            gl::glCompileShader(shader);
            gl::glAttachShader(program, shader);
        }
        gl::glLinkProgram(program);
        let mut linked = 0;
        gl::glGetProgramiv(program, gl::GL_LINK_STATUS, &mut linked);
        let mut log = [0u8; 1024];
        gl::glGetProgramInfoLog(program, log.len() as i32 - 1, null_mut(), log.as_mut_ptr().cast());
        assert_eq!(linked, 1, "{}", String::from_utf8_lossy(&log));

        gl::glUseProgram(program);
        gl::glViewport(0, 0, SIZE, SIZE);
        gl::glClearColor(1.0, 0.0, 0.0, 1.0);
        gl::glClear(gl::GL_COLOR_BUFFER_BIT);
        gl::glDrawArrays(gl::GL_TRIANGLES, 0, 3);
        let mut pixels = vec![[0u8; 4]; (SIZE * SIZE) as usize];
        let into = pixels.as_mut_ptr().cast::<c_void>();
        gl::glReadPixels(0, 0, SIZE, SIZE, gl::GL_RGBA, gl::GL_UNSIGNED_BYTE, into);
        assert_eq!(gl::glGetError(), gl::GL_NO_ERROR);
        // One pixel on each side of the edge may be either.
        let wrong = (0..SIZE * SIZE).filter(|i| {
            let (x, y) = (i % SIZE, i / SIZE);
            let (blue, red) = ([0, 128, 255, 255], [255, 0, 0, 255]);
            let near = |want: [u8; 4]| pixels[*i as usize].iter().zip(want).all(|(a, b)| a.abs_diff(b) <= 1);
            match (x + y).cmp(&(SIZE - 1)) {
                std::cmp::Ordering::Less => !near(blue),
                std::cmp::Ordering::Equal => !near(blue) && !near(red),
                std::cmp::Ordering::Greater => !near(red),
            }
        });
        assert_eq!(wrong.count(), 0, "pixels that aren't as drawn");

        // No arrays are read from the program's memory.
        let array = [0f32; 6];
        gl::glVertexAttribPointer(0, 2, gl::GL_FLOAT, 0, 0, array.as_ptr().cast());
        assert_eq!(gl::glGetError(), gl::GL_INVALID_OPERATION, "an array from the program's memory was taken");
        // WebGL's rules are on: it has no strides longer than this.
        gl::glVertexAttribPointer(0, 2, gl::GL_FLOAT, 0, 256, null());
        assert_eq!(gl::glGetError(), gl::GL_INVALID_VALUE, "a stride that WebGL doesn't have was taken");

        gl::eglMakeCurrent(display, null_mut(), null_mut(), null_mut());
        assert_eq!(gl::eglDestroyContext(display, context), 1);
        assert_eq!(gl::eglTerminate(display), 1);
    }
}
