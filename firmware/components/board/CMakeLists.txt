idf_component_register(
    SRCS "board_power.c" "board_i2c.c" "rtc_pcf85063.c" "shtc3.c"
    INCLUDE_DIRS "include"
    REQUIRES esp_driver_gpio esp_driver_i2c esp_adc esp_driver_usb_serial_jtag
)
