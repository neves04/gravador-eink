idf_component_register(
    SRCS "main.c" "console.c" "recorder.c" "ui.c"
    INCLUDE_DIRS "."
    REQUIRES esp_driver_usb_serial_jtag board display buttons audio storage nvs_flash esp_timer console mbedtls esp_rom esp_driver_gpio esp_psram esp_app_format spi_flash
)
