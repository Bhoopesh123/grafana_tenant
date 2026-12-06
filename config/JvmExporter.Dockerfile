FROM eclipse-temurin:21-jre
ADD --chmod=0444 https://github.com/prometheus/jmx_exporter/releases/download/1.5.0/jmx_prometheus_standalone-1.5.0.jar /opt/jmx-exporter.jar
COPY jvm-exporter.yaml /etc/jvm-exporter.yaml
USER 10001:10001
ENTRYPOINT ["java", "-Dcom.sun.management.jmxremote.host=127.0.0.1", "-Dcom.sun.management.jmxremote.port=9010", "-Dcom.sun.management.jmxremote.rmi.port=9010", "-Djava.rmi.server.hostname=127.0.0.1", "-Dcom.sun.management.jmxremote.authenticate=false", "-Dcom.sun.management.jmxremote.ssl=false", "-jar", "/opt/jmx-exporter.jar", "9404", "/etc/jvm-exporter.yaml"]
